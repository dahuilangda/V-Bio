from __future__ import annotations

from typing import Any, List, Tuple

from flask import Response, jsonify, request

from management_api.gateway_call import GatewayCall
from management_api.gateway_quick_forward import authorize_quick
from management_api.lead_opt_overlay import OverlayBusyError


def handle_lead_optimization_pocket_overlay(gateway: Any) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "lead_opt_pocket_overlay", log="Lead optimization pocket overlay failed")
    try:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            payload = {}
        project_id = str(payload.get("project_id") or request.args.get("project_id") or "").strip() or None
        call.project_id = project_id
        # 不设 loopback 捷径：反代下 remote_addr 恒为 127.0.0.1，会构成跨项目越权。
        authorize_quick(gateway, call, project_id, require_submit=True)

        complex_structure_text = str(payload.get("complex_structure_text") or "").strip()
        complex_structure_format = str(payload.get("complex_structure_format") or "cif").strip().lower()
        ligand_chain_id_text = str(payload.get("ligand_chain_id") or "").strip()
        residues_raw = payload.get("residues")

        if not complex_structure_text:
            return call.reject("'complex_structure_text' is required.", 400)
        if complex_structure_format not in {"pdb", "cif", "mmcif"}:
            return call.reject("'complex_structure_format' must be 'pdb' or 'cif'.", 400)
        if not ligand_chain_id_text:
            return call.reject("'ligand_chain_id' is required.", 400)
        if not isinstance(residues_raw, list) or not residues_raw:
            return call.reject("'residues' must be a non-empty array.", 400)

        ligand_chain_ids = [part.strip() for part in ligand_chain_id_text.split(",") if part.strip()]
        residue_pairs: List[tuple[str, int]] = []
        seen_pairs: set[tuple[str, int]] = set()
        for row in residues_raw:
            item = row if isinstance(row, dict) else {}
            chain_id = str(item.get("chain_id") or item.get("chainId") or "").strip()
            residue_number_raw = item.get("residue_number") or item.get("residue")
            try:
                residue_number = int(residue_number_raw)
            except Exception:
                residue_number = 0
            if not chain_id or residue_number <= 0:
                continue
            key = (chain_id, residue_number)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            residue_pairs.append(key)

        if not residue_pairs:
            return call.reject("No valid residues were provided for pocket overlay.", 400)

        overlay_text, overlay_format = gateway.lead_opt_overlay_service.build_overlay(
            complex_structure_text=complex_structure_text,
            complex_structure_format=complex_structure_format,
            ligand_chain_ids=ligand_chain_ids,
            residue_pairs=residue_pairs,
        )
        return call.complete(
            jsonify(
                {
                    "overlay_structure_text": overlay_text,
                    "overlay_structure_format": overlay_format,
                    "residue_count": len(residue_pairs),
                }
            ),
            200,
            succeeded=True,
        )
    except OverlayBusyError as exc:
        return call.reject(str(exc), 429)
    except TimeoutError as exc:
        return call.reject(str(exc), 504)
    except Exception as exc:
        return call.fail(exc)
