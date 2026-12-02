from __future__ import annotations

import time
from typing import Any, Optional, Tuple

import requests
from flask import Response, jsonify, request

from management_api.runtime_proxy import RuntimeProxyBusyError


def _forward(gateway: Any, *, action: str, upstream_path: str, payload: Optional[dict]) -> Tuple[Response, int]:
    started = time.perf_counter()
    project_id: Optional[str] = None
    token = None

    try:
        project_id = gateway._read_project_id_from_query()
        token = gateway._authorize_project_read(
            project_id, (request.headers.get("X-API-Token") or "").strip())
        upstream = (
            gateway._proxy_post_json(upstream_path, payload) if payload is not None
            else gateway._proxy_get(upstream_path, {}))
        response, status_code = gateway._build_flask_response(upstream)
        gateway._record_usage(
            token, action=action, status_code=status_code, succeeded=200 <= status_code < 400,
            started_at=started, project_id=project_id, task_id=None)
        return response, status_code
    except PermissionError as exc:
        return gateway._forbidden(str(exc), token, action, started, project_id)
    except requests.Timeout:
        gateway._record_usage(
            token, action=action, status_code=504, succeeded=False,
            started_at=started, project_id=project_id, task_id=None)
        return jsonify({"error": "Upstream runtime request timed out"}), 504
    except RuntimeProxyBusyError as exc:
        gateway._record_usage(
            token, action=action, status_code=429, succeeded=False,
            started_at=started, project_id=project_id, task_id=None)
        return jsonify({"error": str(exc)}), 429
    except Exception:
        gateway.logger.exception("Capability forward failed for %s", upstream_path)
        gateway._record_usage(
            token, action=action, status_code=500, succeeded=False,
            started_at=started, project_id=project_id, task_id=None)
        return jsonify({"error": "Internal server error"}), 500


def handle_capabilities(gateway: Any) -> Tuple[Response, int]:
    return _forward(gateway, action="read_capabilities", upstream_path="/capabilities", payload=None)


def handle_ccd_resolve(gateway: Any) -> Tuple[Response, int]:
    return _forward(
        gateway, action="resolve_ccd", upstream_path="/ccd/resolve",
        payload=request.get_json(silent=True) or {})
