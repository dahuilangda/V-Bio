from __future__ import annotations

import hashlib
import logging
from typing import Any, Callable

from flask import jsonify, request
from rdkit import Chem

from backend.core.engine_capabilities import (
    ENGINES,
    active_engine_ids,
    engine_constraints_by_workflow,
    engine_features_by_workflow,
)
from backend.runtime.backends import is_structure_backend, structure_backend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.custom_ccd_builder import _find_residue_backbone_topology, _normalize_custom_ccd_molecules


def engine_capabilities(name: str) -> dict:
    engine = dict(ENGINES[name])
    engine.update(engine_delivery(name))
    engine["features_by_workflow"] = engine_features_by_workflow(name)
    engine["constraints_by_workflow"] = engine_constraints_by_workflow(name)
    return engine


def engine_delivery(name: str) -> dict:
    if not is_structure_backend(name):
        return dict.fromkeys(("cyclic_mode", "template_mode", "msa_mode", "chain_id_requirement"))
    backend = structure_backend(name)
    delivery = {mode: getattr(backend, mode).value for mode in ("cyclic_mode", "template_mode", "msa_mode")}
    delivery["chain_id_requirement"] = backend.chain_id_requirement
    return delivery


def resolve_molecule(raw: Any) -> dict:
    entry = dict(raw) if isinstance(raw, dict) else {}
    smiles = str(entry.get('smiles') or '').strip()
    if not str(entry.get('ccd') or '').strip():
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            raise ValueError(f'无法解析 SMILES: {smiles or "(empty)"}')
        entry['ccd'] = f"U{hashlib.sha1(Chem.MolToSmiles(mol).encode()).hexdigest()[:7].upper()}"
    molecule = _normalize_custom_ccd_molecules([entry])[0]
    if molecule['kind'] == 'residue' and not molecule['backbone']:
        topology = _find_residue_backbone_topology(Chem.MolFromSmiles(molecule['smiles']))
        molecule['backbone'] = {
            'n': topology['n_idx'], 'ca': topology['path'][1], 'c': topology['c_idx'],
            'o': topology['o_idx'], 'oxt': topology['oxt_idx'],
        }
    return molecule


def register_capabilities_routes(app, require_api_token: Callable, logger: logging.Logger) -> None:
    @app.route('/capabilities', methods=['GET'])
    @require_api_token
    def capabilities():
        return jsonify({'engines': {name: engine_capabilities(name) for name in active_engine_ids()}})

    @app.route('/ccd/resolve', methods=['POST'])
    @require_api_token
    def resolve_ccd():
        payload = request.get_json(silent=True) or {}
        backend = str(payload.get('backend') or '').strip().lower()
        molecules = payload.get('molecules')
        if not is_structure_backend(backend):
            return jsonify({'error': f"Unsupported backend '{backend}'."}), 400
        if not isinstance(molecules, list):
            return jsonify({'error': 'molecules must be a list.'}), 400
        try:
            resolved = [resolve_molecule(molecule) for molecule in molecules]
            structure_backend(backend).validate_ccd_input(PredictionRequest.empty(), resolved)
        except ValueError as exc:
            return jsonify({'error': str(exc), 'backend': backend}), 400
        return jsonify({'backend': backend, 'molecules': resolved})
