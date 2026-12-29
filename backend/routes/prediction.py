from __future__ import annotations

import base64
import json
import re
from typing import Any, Callable, Dict, Optional

import yaml
from flask import jsonify, request
from rdkit import Chem
from backend.core.auth import request_owner
from backend.core.engine_capabilities import (
    active_engine_ids,
    engine_supports_feature,
    get_engine,
    target_structure_error,
)
from backend.runtime.backends import (
    is_structure_backend,
    structure_backend,
    validate_prediction_input,
)
from backend.runtime.design_strategy import rfd4_score_backend
from backend.scheduling.capability_router import capability_schedule_class
from backend.scheduling.dispatch import dispatch_task
from backend.runtime.custom_ccd_builder import normalize_backbone_override
from backend.runtime.nesso_backend import normalize_nesso_screening_input_yaml
from backend.runtime.screening_library import merge_screening_compounds_file_into_yaml
from backend.services.common_utils import error_payload

MSA_MODES = ('auto', 'uniref', 'env', 'none')


def _parse_prediction_properties(raw_value: Optional[str]) -> Optional[Dict[str, Any]]:
    if raw_value is None or not str(raw_value).strip():
        return None
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_prediction_property_entry(properties: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ligand = str(properties.get('ligand') or properties.get('binder') or '').strip()
    binder = str(properties.get('binder') or properties.get('ligand') or '').strip()
    if not ligand and not binder:
        return None

    entry: Dict[str, Any] = {
        'ligand': ligand or binder,
        'binder': binder or ligand,
    }
    target = str(properties.get('target') or '').strip()
    if target:
        entry['target'] = target
    return entry


def _merge_prediction_properties_into_yaml(
    yaml_content: str,
    properties: Optional[Dict[str, Any]],
) -> tuple[str, bool]:
    entry = _normalize_prediction_property_entry(properties or {})
    if not entry:
        return yaml_content, False

    data = yaml.safe_load(yaml_content) or {}
    if not isinstance(data, dict):
        return yaml_content, False

    raw_properties = data.get('properties')
    if isinstance(raw_properties, list):
        property_entries = [item for item in raw_properties if isinstance(item, dict)]
    elif isinstance(raw_properties, dict):
        property_entries = [raw_properties]
    else:
        property_entries = []

    merged = False
    for candidate in property_entries:
        if any(str(candidate.get(key) or '').strip() for key in ('ligand', 'binder', 'target')):
            candidate.update(entry)
            merged = True
            break
    if not merged:
        property_entries.insert(0, entry)

    if bool(properties.get('affinity')):
        ligand_chain = str(entry.get('ligand') or entry.get('binder') or '').strip()
        has_affinity_property = any(
            isinstance(prop, dict) and isinstance(prop.get('affinity'), dict)
            for prop in property_entries
        )
        if ligand_chain and not has_affinity_property:
            property_entries.insert(0, {'affinity': {'binder': ligand_chain}})

    data['properties'] = property_entries
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True), True


def _yaml_has_ligand_annotation(yaml_content: str, payload: Optional[dict] = None) -> bool:
    data = payload
    if data is None:
        try:
            data = yaml.safe_load(yaml_content) or {}
        except Exception:
            return False
    if not isinstance(data, dict):
        return False

    sequences = data.get('sequences')
    if isinstance(sequences, list):
        for item in sequences:
            if isinstance(item, dict) and isinstance(item.get('ligand'), dict):
                ligand_id = item['ligand'].get('id')
                if ligand_id:
                    return True

    raw_properties = data.get('properties')
    if isinstance(raw_properties, dict):
        property_entries = [raw_properties]
    elif isinstance(raw_properties, list):
        property_entries = [item for item in raw_properties if isinstance(item, dict)]
    else:
        property_entries = []
    for entry in property_entries:
        if str(entry.get('ligand') or entry.get('binder') or '').strip():
            return True
        affinity = entry.get('affinity')
        if isinstance(affinity, dict) and str(affinity.get('binder') or affinity.get('chain') or '').strip():
            return True
    return False


def _validate_yaml_ligands(yaml_content: str, payload: Optional[dict] = None) -> Optional[str]:
    """Reject ligand SMILES that cannot be processed."""
    data = payload
    if data is None:
        try:
            data = yaml.safe_load(yaml_content) or {}
        except Exception:
            return None
    if not isinstance(data, dict):
        return None
    sequences = data.get('sequences')
    if not isinstance(sequences, list):
        return None
    for item in sequences:
        if not (isinstance(item, dict) and isinstance(item.get('ligand'), dict)):
            continue
        smiles = str(item['ligand'].get('smiles') or '').strip()
        if not smiles:
            continue
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            return f"配体 SMILES 无法解析: {smiles!r}"
        if mol.GetNumBonds() == 0 and mol.GetNumAtoms() > 1:
            return (
                f"配体 SMILES {smiles!r} 是 disconnected 组（无化学键的多个原子）。"
                "请输入完整的共价分子 SMILES。"
            )
    return None


def _parse_custom_ccd_molecules(raw_value: Optional[str]) -> Optional[list[Dict[str, Any]]]:
    if raw_value is None or not str(raw_value).strip():
        return []
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    molecules: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, dict):
            return None
        ccd = str(item.get('ccd') or item.get('ccdCode') or '').strip().upper()
        if not re.fullmatch(r'[A-Z0-9_-]{1,12}', ccd):
            return None
        smiles = str(item.get('smiles') or '').strip()
        if not smiles:
            return None
        kind = str(item.get('kind') or 'residue').strip().lower()
        if kind not in {'residue', 'ligand'}:
            return None
        if ccd in seen:
            return None
        seen.add(ccd)
        base_residue = str(item.get('baseResidue') or item.get('base_residue') or '').strip().upper()
        if base_residue and not re.fullmatch(r'[A-Z]', base_residue):
            return None
        backbone = item.get('backbone')
        if backbone is not None and normalize_backbone_override(backbone) is None:
            return None
        molecules.append({
            'ccd': ccd,
            'smiles': smiles,
            'base_residue': base_residue[:1],
            'label': str(item.get('label') or '').strip()[:80],
            'kind': kind,
            'backbone': normalize_backbone_override(backbone) if backbone is not None else None,
            'cTerminalAmidated': bool(item.get('cTerminalAmidated')),
        })
    return molecules

def register_prediction_routes(
    app,
    *,
    require_api_token,
    logger,
    config_module,
    predict_task,
    parse_bool: Callable[[Optional[str], bool], bool],
    parse_int: Callable[[Optional[str], Optional[int]], Optional[int]],
    infer_use_msa_server_from_yaml_text: Callable[[str], bool],
    extract_template_meta_from_yaml: Callable[[str], Dict[str, Dict]],
    normalize_chain_id_list: Callable[[Any], list[str]],
    select_queue_for_capability: Callable[[str, str], Dict[str, Any]],
    capability_from_prediction_backend: Callable[[str], str],
) -> None:
    def _check_tenant_quota(tenant_id: str) -> Optional[tuple]:
        """Per-tenant daily submission quota backed by Redis."""
        import redis as redis_module
        from datetime import date

        from gpu_manager import get_redis_client

        today = date.today().strftime("%Y%m%d")
        max_daily = int(getattr(config_module, "TENANT_MAX_DAILY", 50))
        if max_daily <= 0:
            return None

        try:
            client = get_redis_client()
            daily_key = f"vbio:quota:daily:{tenant_id}:{today}"
            daily = int(client.get(daily_key) or 0)

            if daily >= max_daily:
                return jsonify({
                    "error": (
                        f"Daily quota exhausted ({daily}/{max_daily}). "
                        "Quota resets at midnight."
                    )
                }), 429
        except redis_module.RedisError:
            logger.warning(
                "Tenant quota check failed (Redis unreachable); "
                "failing open", exc_info=True)
        return None

    def _consume_tenant_quota(tenant_id: str) -> None:
        import redis as redis_module
        from datetime import date

        from gpu_manager import get_redis_client

        today = date.today().strftime("%Y%m%d")
        max_daily = int(getattr(config_module, "TENANT_MAX_DAILY", 50))
        if max_daily <= 0:
            return
        try:
            client = get_redis_client()
            daily_key = f"vbio:quota:daily:{tenant_id}:{today}"
            client.incr(daily_key)
            client.expire(daily_key, 86400)
        except redis_module.RedisError:
            logger.warning(
                "Tenant quota consume failed (Redis unreachable); "
                "failing open", exc_info=True)

    @app.route('/predict', methods=['POST'])
    @require_api_token
    def handle_predict():
        logger.info('Received prediction request.')

        try:
            owner = request_owner(request.headers)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        tenant_id = owner


        if 'yaml_file' not in request.files:
            logger.error("Missing 'yaml_file' in prediction request. Client IP: %s", request.remote_addr)
            return jsonify({'error': "Request form must contain a 'yaml_file' part"}), 400

        yaml_file = request.files['yaml_file']
        if yaml_file.filename == '':
            logger.error("No selected file for 'yaml_file' in prediction request.")
            return jsonify({'error': 'No selected file for yaml_file'}), 400

        try:
            yaml_content = yaml_file.read().decode('utf-8')
        except UnicodeDecodeError:
            logger.error('Failed to decode yaml_file as UTF-8. Client IP: %s', request.remote_addr)
            return jsonify({'error': "Failed to decode yaml_file. Ensure it's a valid UTF-8 text file."}), 400
        except IOError as exc:
            logger.exception('Failed to read yaml_file from request: %s. Client IP: %s', exc, request.remote_addr)
            return jsonify({'error': f'Failed to read yaml_file: {exc}'}), 400

        try:
            yaml.safe_load(yaml_content)
        except yaml.YAMLError as exc:
            return jsonify({'error': f'Invalid YAML: {exc}'}), 400

        yaml_payload: Optional[dict] = None

        def _refresh_payload() -> None:
            nonlocal yaml_payload
            try:
                parsed = yaml.safe_load(yaml_content)
            except Exception:
                yaml_payload = None
                return
            yaml_payload = parsed if isinstance(parsed, dict) else None

        _refresh_payload()
        request_properties = _parse_prediction_properties(request.form.get('properties'))
        if request.form.get('properties') and request_properties is None:
            return jsonify({'error': "Invalid 'properties' form field. Expected a JSON object."}), 400
        if request_properties:
            try:
                yaml_content, properties_merged = _merge_prediction_properties_into_yaml(
                    yaml_content,
                    request_properties,
                )
                _refresh_payload()
                if properties_merged:
                    logger.info(
                        'Merged explicit prediction properties into yaml_file for client %s.',
                        request.remote_addr,
                    )
            except Exception as exc:
                logger.exception('Failed to merge prediction properties into YAML for %s: %s', request.remote_addr, exc)
                return jsonify({'error': f"Failed to merge 'properties' into yaml_file: {exc}"}), 400

        require_ipsae = parse_bool(request.form.get('require_ipsae'), False)
        if require_ipsae and not _yaml_has_ligand_annotation(yaml_content, payload=yaml_payload):
            return jsonify({
                'error': "IPSAE requested but yaml_file does not declare ligand/binder chain. Provide properties.target and properties.ligand/binder.",
            }), 400

        use_msa_server_raw = request.form.get('use_msa_server')
        if use_msa_server_raw is None or not str(use_msa_server_raw).strip():
            use_msa_server = infer_use_msa_server_from_yaml_text(yaml_content)
            logger.info(
                'use_msa_server missing in form; inferred as %s from YAML for client %s.',
                use_msa_server,
                request.remote_addr,
            )
        else:
            use_msa_server = parse_bool(use_msa_server_raw, False)
        msa_mode_raw = str(request.form.get('msa_mode') or '').strip()
        if msa_mode_raw and msa_mode_raw not in MSA_MODES:
            return jsonify({'error': f"Invalid msa_mode '{msa_mode_raw}'. Use one of: {', '.join(sorted(MSA_MODES))}."}), 400
        msa_mode = msa_mode_raw or 'auto'
        if msa_mode == 'none':
            use_msa_server = False
        logger.info('msa_mode=%s (use_msa_server=%s) for client %s.',
                    msa_mode, use_msa_server, request.remote_addr)

        model_name = request.form.get('model', None)
        if model_name:
            logger.info('model parameter received: %s for client %s.', model_name, request.remote_addr)

        backend = str(request.form.get('backend', '')).strip().lower()
        requested_workflow = str(request.form.get('workflow', 'prediction')).strip().lower()
        if requested_workflow in {'peptide', 'peptide_designer', 'designer'}:
            requested_workflow = 'peptide_design'
        elif requested_workflow in {'virtual screening', 'virtual-screening', 'screening', 'vs'}:
            requested_workflow = 'virtual_screening'
        if not backend:
            backend = 'protenix2dock' if requested_workflow in {'peptide_design'} else 'protenix'
        if backend in {'nesso1', 'nesso-1'}:
            backend = 'nesso'
        if backend in {'boltz2dock', 'boltz-2-dock'}:
            return jsonify({'error': "Backend 'boltz2dock' 已下线；肽设计请使用 Protenix2Dock。"}), 400
        elif backend in {'protenix2dock', 'protenix-2-dock'}:
            if requested_workflow not in {'prediction', 'peptide_design', 'lead_optimization'}:
                return jsonify({'error': "Backend 'protenix2dock' is only available for the prediction, peptide_design and lead_optimization workflows."}), 400
            backend = 'protenix2dock'
        elif backend in {'mol1', 'mol-1'}:
            backend = 'mol1'
        elif backend in {'mol1dock', 'mol-1-dock'}:
            return jsonify({'error': "Backend 'mol1dock' 已下线；肽设计请使用 Protenix2Dock。"}), 400
        elif get_engine(backend) is None or get_engine(backend).get('status') != 'active':
            return jsonify({'error': f"Invalid backend '{backend}'. Must be one of: {', '.join(active_engine_ids())}."}), 400
        logger.info('backend parameter received: %s for client %s.', backend, request.remote_addr)
        if requested_workflow not in {'prediction', 'peptide_design', 'virtual_screening', 'lead_optimization'}:
            return jsonify({
                'error': (
                    f"Invalid workflow '{requested_workflow}'. Must be one of: "
                    'prediction, peptide_design, virtual_screening, lead_optimization.'
                )
            }), 400
        if requested_workflow not in (get_engine(backend).get('workflows') or []):
            return jsonify({
                'error': f"{backend} does not run the {requested_workflow} workflow.",
                'backend': backend,
                'workflow': requested_workflow,
            }), 400

        compounds_upload = request.files.get('compounds_file')
        if compounds_upload is not None and str(compounds_upload.filename or '').strip():
            if requested_workflow != 'virtual_screening':
                return jsonify({
                    'error': 'compounds_file is only accepted for workflow=virtual_screening.',
                    'workflow': requested_workflow,
                }), 400
            try:
                compounds_text = compounds_upload.read().decode('utf-8')
            except (UnicodeDecodeError, IOError) as exc:
                logger.error("Failed to read compounds_file: %s. Client IP: %s", exc, request.remote_addr)
                return jsonify({'error': "Failed to read compounds_file. Ensure it's a valid UTF-8 text file."}), 400
            try:
                yaml_content = merge_screening_compounds_file_into_yaml(yaml_content, compounds_text)
                _refresh_payload()
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400

        ligand_error = _validate_yaml_ligands(yaml_content, payload=yaml_payload)
        if ligand_error:
            logger.warning("Rejected prediction submit: %s. Client IP: %s", ligand_error, request.remote_addr)
            return jsonify({'error': ligand_error}), 400

        low_vram = parse_bool(request.form.get('low_vram'), False)
        if requested_workflow == 'virtual_screening':
            try:
                normalize_nesso_screening_input_yaml(yaml_content)
            except ValueError as exc:
                return jsonify({'error': str(exc), 'backend': backend, 'workflow': 'virtual_screening'}), 400

        if engine_supports_feature(backend, 'msa', requested_workflow):
            yaml_requires_msa = infer_use_msa_server_from_yaml_text(yaml_content)
            if yaml_requires_msa:
                msa_server_url = str(getattr(config_module, 'MSA_SERVER_URL', '') or '').strip()
                if not msa_server_url:
                    return jsonify({
                        'error': 'MSA_SERVER_URL is required for backend execution.',
                        'backend': backend,
                    }), 503
                if not use_msa_server:
                    logger.info(
                        'Set use_msa_server=True for backend=%s because the YAML requires external MSA generation (client=%s).',
                        backend,
                        request.remote_addr,
                    )
                use_msa_server = True
            else:
                if use_msa_server:
                    logger.info(
                        'Set use_msa_server=False for backend=%s because the YAML does not require external MSA generation (client=%s).',
                        backend,
                        request.remote_addr,
                    )
                use_msa_server = False
        else:
            if use_msa_server:
                logger.info(
                    'Force use_msa_server=False for backend=%s: no MSA input '
                    'contract (client=%s).', backend, request.remote_addr,
                )
            use_msa_server = False

        workflow = requested_workflow

        peptide_design_options = {}
        if workflow == 'peptide_design':
            peptide_opts_raw = request.form.get('peptide_design_options')
            if peptide_opts_raw:
                try:
                    parsed = json.loads(peptide_opts_raw)
                    if isinstance(parsed, dict):
                        peptide_design_options = parsed
                    else:
                        return jsonify({
                            'error': 'peptide_design_options must be a JSON object.',
                        }), 400
                except json.JSONDecodeError as exc:
                    return jsonify({
                        'error': f'Invalid peptide_design_options JSON: {exc}',
                    }), 400
            design_mode_key = (
                'peptideDesignMode' if peptide_design_options.get('peptideDesignMode')
                else 'peptide_design_mode' if peptide_design_options.get('peptide_design_mode')
                else None
            )
            design_mode_raw = peptide_design_options.get(design_mode_key) if design_mode_key else None
            from backend.services.common_utils import normalize_peptide_design_mode
            if design_mode_raw is not None and normalize_peptide_design_mode(design_mode_raw) != str(design_mode_raw).strip().lower():
                return jsonify({
                    'error': f"Invalid {design_mode_key} '{design_mode_raw}'. Use one of: linear, cyclic, bicyclic.",
                }), 400
            design_mode = normalize_peptide_design_mode(design_mode_raw or 'linear')
            if design_mode == 'bicyclic':
                from backend.runtime import bicyclic_linkers as _bcl
                seed_mask = str(peptide_design_options.get('peptideSequenceMask')
                                or peptide_design_options.get('peptide_sequence_mask') or '').strip()
                if not seed_mask:
                    return jsonify({'error': 'bicyclic mode requires peptideSequenceMask (seed sequence).'}), 400
                try:
                    _bcl.get_linker(str(peptide_design_options.get('peptideBicyclicLinkerCcd') or 'ZBR'))
                except ValueError as exc:
                    return jsonify({'error': str(exc)}), 400
                try:
                    len_min = int(peptide_design_options.get('peptideLengthMin') or 0)
                    len_max = int(peptide_design_options.get('peptideLengthMax') or 0)
                except (TypeError, ValueError):
                    return jsonify({'error': 'peptideLengthMin/Max must be integers.'}), 400
                if len_min <= 0 or len_max < len_min:
                    return jsonify({'error': 'bicyclic mode requires peptideLengthMin/Max (Min>0, Max>=Min).'}), 400
                from backend.runtime.peptide_oral import requested as oral_requested
                seed_length = len(seed_mask)
                if peptide_design_options.get('peptideSolubility') is True:
                    seed_length = len(seed_mask.upper().replace('X', ''))
                if not oral_requested(peptide_design_options) and len_min < seed_length + 7:
                    return jsonify({'error': f'bicyclic total length must be >= seed length + 7 '
                                             f'({seed_length} + 7 = {seed_length + 7}); got Min={len_min}.'}), 400
                pocket_given = bool(
                    str(peptide_design_options.get('peptidePocketResidues')
                        or peptide_design_options.get('peptide_pocket_residues') or '').strip()
                    or str(peptide_design_options.get('peptidePocketCenter')
                           or peptide_design_options.get('peptide_pocket_center') or '').strip())
                if not pocket_given:
                    return jsonify({'error': 'bicyclic mode requires pocket targeting: peptidePocketResidues '
                                             '(author numbering, e.g. "A:41,D:92") or peptidePocketCenter.'}), 400
        proposer_backend_sel = str(
            peptide_design_options.get('peptideProposerBackend')
            or peptide_design_options.get('peptide_proposer_backend') or 'esm3'
        ).strip().lower() if workflow == 'peptide_design' else ''
        proposer_uses_rfd4 = proposer_backend_sel == 'rfd4'
        if proposer_uses_rfd4 and design_mode == 'bicyclic':
            from backend.runtime import bicyclic_linkers as _bcl
            _linker = peptide_design_options.get('peptideBicyclicLinkerCcd') or _bcl.default_linker('rfd4')
            if not _bcl.supported_by(_linker, 'rfd4'):
                return jsonify({'error': (
                    f"RFD4 bicyclic design cannot close with the linker {_linker}; use one of "
                    f"{sorted(c for c in _bcl.LINKERS if _bcl.supported_by(c, 'rfd4'))}.")}), 400
        if workflow == 'peptide_design':
            from backend.runtime.peptide_docking import docking_mode
            from backend.runtime.peptide_oral import request_error as oral_request_error
            oral_error = oral_request_error(
                peptide_design_options, design_mode,
                str(peptide_design_options.get('peptideChirality')
                    or peptide_design_options.get('peptide_chirality') or 'l').strip().lower(),
                proposer_backend_sel)
            if oral_error:
                return jsonify({'error': oral_error}), 400
            try:
                docking_mode(peptide_design_options, backend, proposer_backend_sel)
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400

        priority = request.form.get('priority', 'default').lower()
        if priority not in ['high', 'default']:
            logger.warning("Invalid priority '%s' provided by client %s. Defaulting to 'default'.", priority, request.remote_addr)
            priority = 'default'
        try:
            requested_capability = capability_from_prediction_backend(backend)
        except ValueError as exc:
            return jsonify({'error': str(exc), 'backend': backend}), 400
        if proposer_uses_rfd4:
            requested_capability = 'rfd4'
        queue_selection = select_queue_for_capability(requested_capability, priority)
        if not bool(queue_selection.get('online', False)):
            return jsonify({
                'error': 'No online workers available for requested capability.',
                'capability': requested_capability,
                'queue_selection': queue_selection,
            }), 503
        subtask_capability = requested_capability
        if proposer_uses_rfd4:
            try:
                subtask_capability = capability_from_prediction_backend(
                    rfd4_score_backend(backend, peptide_design_options))
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400
            scorer_selection = select_queue_for_capability(subtask_capability, priority)
            if not bool(scorer_selection.get('online', False)):
                return jsonify({
                    'error': 'No online workers available for the RFD4 scoring backend.',
                    'capability': subtask_capability,
                    'queue_selection': scorer_selection,
                }), 503
        target_queue = str(queue_selection.get('queue') or '').strip()
        if not target_queue:
            return jsonify({'error': 'Resolved queue is empty for requested capability.', 'queue_selection': queue_selection}), 500
        parent_queue_selection = None
        if workflow == 'peptide_design':
            parent_queue_selection = select_queue_for_capability('peptide_design', 'default')
            if not bool(parent_queue_selection.get('online', False)):
                return jsonify({
                    'error': 'No online CPU orchestration workers available for peptide workflow.',
                    'capability': 'peptide_design',
                    'queue_selection': parent_queue_selection,
                }), 503
            target_queue = str(parent_queue_selection.get('queue') or '').strip()
            if not target_queue:
                return jsonify({'error': 'Resolved queue is empty for peptide parent workflow.', 'queue_selection': parent_queue_selection}), 500
        logger.info(
            'Prediction priority: %s, capability: %s, targeting queue: %s for client %s.',
            priority,
            requested_capability,
            target_queue,
            request.remote_addr,
        )

        notify_email = str(request.form.get('notify_email') or '').strip()
        if notify_email:
            from backend.services.mailer import is_valid_notify_email
            if not is_valid_notify_email(notify_email):
                return jsonify({'error': "notify_email must be a valid email address."}), 400
        engine = structure_backend(backend) if is_structure_backend(backend) else None
        seed_value = parse_int(request.form.get('seed'), None)
        if engine is not None and requested_workflow != 'peptide_design':
            seed_value = engine.resolve_seed(seed_value)
        msa_label = (
            engine.msa_mode_label(yaml_content, msa_mode)
            if engine is not None and requested_workflow == 'prediction' else None
        )

        custom_ccd_molecules = _parse_custom_ccd_molecules(request.form.get('custom_ccd_molecules'))
        if custom_ccd_molecules is None:
            return jsonify({'error': 'Invalid custom_ccd_molecules payload.'}), 400

        if requested_workflow == 'prediction' and not is_structure_backend(backend):
            return jsonify({'error': f"'{backend}' is not a structure prediction engine.",
                            'backend': backend}), 400

        template_inputs = []
        template_meta_raw = request.form.get('template_meta')
        template_meta = []
        if template_meta_raw:
            try:
                template_meta = json.loads(template_meta_raw)
            except json.JSONDecodeError:
                return jsonify({'error': 'Invalid template_meta JSON.'}), 400
            if not isinstance(template_meta, list):
                return jsonify({'error': 'template_meta must be a JSON list.'}), 400
        yaml_template_meta_map = extract_template_meta_from_yaml(yaml_content)

        meta_map = {
            entry.get('file_name'): entry
            for entry in template_meta
            if isinstance(entry, dict) and entry.get('file_name')
        }

        template_files = request.files.getlist('template_files')
        for uploaded in template_files:
            if not uploaded or not uploaded.filename:
                continue
            filename = uploaded.filename
            content_bytes = uploaded.read()
            meta = meta_map.get(filename) or yaml_template_meta_map.get(filename, {})
            fmt = meta.get('format')
            if not fmt:
                lower_name = filename.lower()
                fmt = 'pdb' if lower_name.endswith('.pdb') else 'cif'
            target_chain_ids = normalize_chain_id_list(meta.get('target_chain_ids') or meta.get('chain_id'))
            template_inputs.append({
                'file_name': filename,
                'format': fmt,
                'template_chain_id': meta.get('template_chain_id'),
                'target_chain_ids': target_chain_ids,
                'content_base64': base64.b64encode(content_bytes).decode('utf-8'),
            })

        scoring_backend = (rfd4_score_backend(backend, peptide_design_options)
                           if proposer_uses_rfd4 else backend)
        if template_inputs and not engine_supports_feature(scoring_backend, 'template', workflow):
            return jsonify({'error': f"{scoring_backend} does not support structure template uploads.",
                            'backend': backend}), 400
        if workflow == 'peptide_design':
            missing_target = target_structure_error(proposer_backend_sel, design_mode, template_inputs)
            if missing_target:
                return jsonify({'error': missing_target, 'backend': backend}), 400
        if not is_structure_backend(scoring_backend):
            return jsonify({'error': f"'{scoring_backend}' is not a structure engine.", 'backend': backend}), 400
        if workflow == 'peptide_design' and proposer_backend_sel == 'rfd4':
            from backend.runtime.rfd4_strategy import request_error as _rfd4_request_error
            _rfd4_error = _rfd4_request_error(design_mode, peptide_design_options, custom_ccd_molecules)
            if _rfd4_error:
                return jsonify({'error': _rfd4_error}), 400
        try:
            if workflow == 'peptide_design' and peptide_design_options.get('peptideOralDelivery') is True:
                from backend.runtime.peptide_design_backend import oral_residue_donors
                oral_residue_donors(peptide_design_options, custom_ccd_molecules)
            mode = request.form.get("protenix2dock_mode", "fixed").strip().lower()
            if "protenix2dock_mode" in request.form and (backend != "protenix2dock" or workflow != "prediction"):
                raise ValueError("protenix2dock_mode requires a Protenix2Dock prediction")
            validate_prediction_input(scoring_backend, yaml_content, custom_ccd_molecules, template_inputs,
                                      workflow=workflow, protenix2dock_mode=mode)
        except ValueError as input_error:
            return jsonify({'error': str(input_error), 'backend': backend}), 400
        if backend == 'esmfold2' and workflow == 'peptide_design':
            opts = peptide_design_options if isinstance(peptide_design_options, dict) else {}
            if opts.get('peptidePocketResidues') or opts.get('peptidePocketCenter'):
                return jsonify({
                    'error': 'ESMFold2 scoring does not support pocket restraints; '
                             'use protenix or mol1 as the scoring backend.',
                    'backend': backend,
                }), 400

        peptide_structure_input = None
        if workflow == 'peptide_design':
            uploaded_pep = request.files.get('peptide_structure_file')
            if uploaded_pep and uploaded_pep.filename:
                pep_meta_raw = request.form.get('peptide_structure_meta')
                pep_meta = {}
                if pep_meta_raw:
                    try:
                        parsed_pep_meta = json.loads(pep_meta_raw)
                        if isinstance(parsed_pep_meta, dict):
                            pep_meta = parsed_pep_meta
                    except json.JSONDecodeError:
                        logger.warning('Invalid peptide_structure_meta JSON; ignoring metadata.')
                pep_fmt = pep_meta.get('format')
                if not pep_fmt:
                    pep_fmt = 'pdb' if uploaded_pep.filename.lower().endswith('.pdb') else 'cif'
                peptide_structure_input = {
                    'file_name': uploaded_pep.filename,
                    'format': str(pep_fmt).lower(),
                    'chain_id': str(pep_meta.get('chain_id') or '').strip(),
                    'content_base64': base64.b64encode(uploaded_pep.read()).decode('utf-8'),
                }

        project_id_form = str(request.form.get('project_id') or '').strip()
        predict_args = {
            'yaml_content': yaml_content,
            'use_msa_server': use_msa_server,
            'msa_mode': msa_mode,
            'model_name': model_name,
            'backend': backend,
            'seed': seed_value,
            'workflow': workflow,
            'low_vram': low_vram,
        }
        if notify_email:
            from backend.services.task_email import notification_context
            predict_args['notify_email'] = notify_email
            predict_args['notify_context'] = notification_context(request.form)
        if project_id_form:
            predict_args['project_id'] = project_id_form
        if workflow == 'peptide_design':
            predict_args['peptide_design_options'] = peptide_design_options
            peptide_target_chain = str(request.form.get('peptide_design_target_chain', '')).strip()
            if peptide_target_chain:
                predict_args['peptide_design_target_chain'] = peptide_target_chain
            subtask_selection = select_queue_for_capability(subtask_capability, 'default')
            predict_args['peptide_subtask_queue'] = str(subtask_selection.get('queue') or '').strip()
            if proposer_backend_sel == 'esm3':
                esm3_selection = select_queue_for_capability('esm3', priority)
                if not bool(esm3_selection.get('online', False)):
                    return jsonify({
                        'error': 'No online workers available for the ESM3 proposal engine.',
                        'capability': 'esm3',
                        'queue_selection': esm3_selection,
                    }), 503
                predict_args['esm3_task_queue'] = str(esm3_selection.get('queue') or '').strip()
            if peptide_structure_input:
                predict_args['peptide_structure_input'] = peptide_structure_input
        if backend == "protenix2dock" and workflow == "prediction":
            predict_args["protenix2dock_mode"] = mode
        if template_inputs:
            predict_args['template_inputs'] = template_inputs
        if custom_ccd_molecules:
            predict_args['custom_ccd_molecules'] = custom_ccd_molecules
        if backend == 'rfd4' or proposer_uses_rfd4:
            rfd4_spec = str(request.form.get('rfd4_spec') or '').strip()
            if rfd4_spec:
                try:
                    parsed = yaml.safe_load(rfd4_spec)
                except yaml.YAMLError as exc:
                    return jsonify({'error': f'Invalid rfd4_spec: {exc}'}), 400
                if not isinstance(parsed, dict) or not parsed:
                    return jsonify({'error': 'rfd4_spec must be a YAML mapping.'}), 400
                predict_args['rfd4_spec'] = rfd4_spec

        quota_response = _check_tenant_quota(tenant_id)
        if quota_response:
            return quota_response

        try:
            task = dispatch_task(
                predict_task, args=[predict_args], queue=target_queue, owner=owner,
                schedule_class=capability_schedule_class(
                    'peptide_design' if workflow == 'peptide_design' else requested_capability,
                    priority))
            logger.info(
                'Task %s dispatched to queue: %s with use_msa_server=%s, backend=%s.',
                task.id,
                target_queue,
                use_msa_server,
                backend,
            )
        except Exception as exc:
            logger.exception('Failed to dispatch Celery task for prediction request from %s: %s', request.remote_addr, exc)
            return jsonify(error_payload('Failed to dispatch prediction task.', details=exc)), 500
        _consume_tenant_quota(tenant_id)
        response_payload = {
            'task_id': task.id,
            'seed': seed_value,
            'msa_mode': msa_label,
            'queue': target_queue,
            'capability': requested_capability,
            'queue_selection': queue_selection,
        }
        if isinstance(parent_queue_selection, dict):
            response_payload['parent_queue_selection'] = parent_queue_selection
        return jsonify(response_payload), 202
