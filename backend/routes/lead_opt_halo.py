from __future__ import annotations

import base64
import logging
import math
from typing import Callable

from flask import jsonify, request

from backend.core.auth import request_owner
from backend.scheduling.capability_router import capability_schedule_class
from backend.scheduling.dispatch import dispatch_task

MODES = ("denovo", "fragment", "scaffold_hop")


def _scoring_engines() -> dict:
    from backend.core.engine_capabilities import engines_with_affinity

    engines = engines_with_affinity("postprocess")
    if not engines:
        raise RuntimeError("no active engine scores affinity for lead optimization")
    return {"supported": engines, "default": "protenix2dock" if "protenix2dock" in engines else engines[0]}


def register_lead_opt_halo_routes(
    app,
    require_api_token: Callable,
    logger: logging.Logger,
    celery_app,
    lead_optimization_halo_task,
    select_queue_for_capability: Callable,
    has_worker_for_queue: Callable,
    load_progress: Callable,
):
    @app.route('/api/lead_optimization/halo_backends', methods=['GET'])
    @require_api_token
    def halo_backends():
        try:
            meta = _scoring_engines()
        except Exception as exc:
            logger.warning('HALO scoring engines unavailable: %s', exc)
            return jsonify({'error': 'Lead optimization scoring is not configured on this node.'}), 503
        from backend.core.engine_capabilities import get_engine
        return jsonify({
            'backends': [
                {'id': b, 'label': get_engine(b)['label'], 'default': b == meta['default']}
                for b in meta['supported']
            ],
            'default': meta['default'],
            'modes': list(MODES),
        })

    @app.route('/api/lead_optimization/halo_optimize', methods=['POST'])
    @require_api_token
    def halo_optimize():
        try:
            payload = request.get_json(silent=True) or {}
        except Exception:
            return jsonify({'error': 'Invalid JSON body.'}), 400

        mode = str(payload.get('mode') or 'fragment').strip().lower()
        if mode not in MODES:
            return jsonify({'error': f"mode must be one of {', '.join(MODES)}."}), 400

        try:
            meta = _scoring_engines()
        except Exception as exc:
            logger.warning('HALO scoring engines unavailable: %s', exc)
            return jsonify({'error': 'Lead optimization scoring is not configured on this node.'}), 503
        backend = str(payload.get('backend') or meta['default']).strip().lower()
        if backend not in meta['supported']:
            return jsonify({
                'error': f"backend must be one of {', '.join(meta['supported'])}."
            }), 400

        protein_upload = payload.get('protein_upload')
        protein_path = str(payload.get('protein_path') or '').strip()
        has_protein = (
            isinstance(protein_upload, dict)
            and str(protein_upload.get('content_base64') or '').strip()
        ) or protein_path
        if not has_protein:
            return jsonify({'error': 'protein structure (protein_upload or protein_path) is required.'}), 400
        if isinstance(protein_upload, dict) and protein_upload.get('content_base64'):
            try:
                base64.b64decode(protein_upload['content_base64'], validate=True)
            except Exception:
                return jsonify({'error': 'protein_upload.content_base64 is not valid base64.'}), 400

        reference_smiles = str(payload.get('reference_smiles') or '').strip()
        keep_fragment = str(payload.get('keep_fragment_smiles') or '').strip()
        pocket = str(payload.get('pocket') or '').strip()
        if mode in ('fragment', 'scaffold_hop') and not (reference_smiles or keep_fragment):
            return jsonify({'error': f"{mode} mode requires reference_smiles or keep_fragment_smiles."}), 400
        if mode == 'denovo' and not (pocket or reference_smiles or keep_fragment):
            return jsonify({'error': "denovo mode requires pocket ('x,y,z') or a reference for placement."}), 400
        if pocket:
            parts = pocket.split(',')
            if len(parts) != 3 or not all(_is_float(part) for part in parts):
                return jsonify({'error': "pocket must be 'x,y,z'."}), 400

        try:
            rounds = int(payload.get('rounds', 6))
            budget = int(payload.get('budget_per_round', 48))
            oracle_timeout_s = int(payload.get('oracle_timeout_s', 7200))
        except (TypeError, ValueError):
            return jsonify({'error': 'rounds, budget_per_round and oracle_timeout_s must be integers.'}), 400
        if not 1 <= rounds <= 100:
            return jsonify({'error': 'rounds must be within 1-100.'}), 400
        if not 1 <= budget <= 512:
            return jsonify({'error': 'budget_per_round must be within 1-512.'}), 400
        if not 60 <= oracle_timeout_s <= 86400:
            return jsonify({'error': 'oracle_timeout_s must be within 60-86400.'}), 400

        queue_info = select_queue_for_capability('lead_opt', priority=str(payload.get('priority') or 'default'))
        if not queue_info.get('online'):
            return jsonify({
                'error': 'No CPU worker is online for the lead_opt capability.',
                'detail': queue_info,
            }), 503

        task_args = {
            'mode': mode,
            'backend': backend,
            'reference_smiles': reference_smiles,
            'keep_fragment_smiles': keep_fragment,
            'edit_atom_indices': str(payload.get('edit_atom_indices') or ''),
            'pocket': pocket,
            'rounds': rounds,
            'budget_per_round': budget,
            'oracle_timeout_s': oracle_timeout_s,
            'seed': payload.get('seed', 0),
            'prior_dir': str(payload.get('prior_dir') or ''),
            'target_name': str(payload.get('target_name') or ''),
            'target_chain': str(payload.get('target_chain') or 'A'),
            'priority': str(payload.get('priority') or 'default'),
        }
        if isinstance(protein_upload, dict) and protein_upload.get('content_base64'):
            task_args['protein_upload'] = {
                'content_base64': protein_upload['content_base64'],
                'file_name': str(protein_upload.get('file_name') or 'target.pdb'),
            }
        elif protein_path:
            task_args['protein_path'] = protein_path
        reference_upload = payload.get('reference_upload')
        if isinstance(reference_upload, dict) and reference_upload.get('content_base64'):
            try:
                base64.b64decode(reference_upload['content_base64'], validate=True)
            except Exception:
                return jsonify({'error': 'reference_upload.content_base64 is not valid base64.'}), 400
            task_args['reference_sdf_upload'] = {
                'content_base64': reference_upload['content_base64'],
                'file_name': str(reference_upload.get('file_name') or 'reference.sdf'),
            }

        try:
            hop_ratio = float(payload.get('scaffold_hop_ratio', 0.4))
        except (TypeError, ValueError):
            return jsonify({'error': 'scaffold_hop_ratio must be a number.'}), 400
        if not 0.0 <= hop_ratio <= 1.0:
            return jsonify({'error': 'scaffold_hop_ratio must be within 0-1.'}), 400
        task_args['scaffold_hop_ratio'] = hop_ratio
        if payload.get('seed') is not None:
            try:
                task_args['seed'] = int(payload['seed'])
            except (TypeError, ValueError):
                return jsonify({'error': 'seed must be an integer.'}), 400

        try:
            owner = request_owner(request.headers)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
        try:
            result = dispatch_task(
                lead_optimization_halo_task, args=[task_args], queue=queue_info['queue'], owner=owner,
                schedule_class=capability_schedule_class('lead_opt', payload.get('priority')))
        except Exception as exc:
            logger.error('HALO optimize dispatch failed: %s', exc, exc_info=True)
            return jsonify({'error': 'Failed to queue HALO task. Check the broker and try again.'}), 500
        logger.info('HALO optimize task %s submitted (mode=%s backend=%s queue=%s)', result.id, mode, backend, queue_info['queue'])
        return jsonify({'task_id': result.id, 'mode': mode, 'backend': backend, 'queue': queue_info['queue']}), 202

    @app.route('/api/lead_optimization/halo_status/<task_id>', methods=['GET'])
    @require_api_token
    def halo_status(task_id: str):
        normalized = str(task_id or '').strip()
        if not normalized:
            return jsonify({'error': 'task_id is required.'}), 400
        progress = load_progress(f"task_status:{normalized}")
        state = 'UNKNOWN'
        info: dict = {}
        if isinstance(progress, dict):
            state = str(progress.get('status') or '').upper()
            info = progress if isinstance(progress, dict) else {}
        async_result = None
        try:
            async_result = celery_app.AsyncResult(normalized)
            celery_state = str(async_result.state or '').upper()
        except Exception:
            celery_state = ''
        terminal = ('SUCCESS', 'FAILURE', 'REVOKED')
        if state not in terminal and celery_state in terminal:
            state = celery_state
        payload = {
            'task_id': normalized,
            'state': state,
            'status': state,
            'info': info,
        }
        if state == 'SUCCESS' and async_result is not None and isinstance(async_result.result, dict):
            payload['result'] = async_result.result
        return jsonify(payload)


def _is_float(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
