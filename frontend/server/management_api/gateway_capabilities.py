from __future__ import annotations

from typing import Any, Optional, Tuple

from flask import Response, request

from management_api.gateway_call import GatewayCall


def _forward(gateway: Any, *, action: str, upstream_path: str, payload: Optional[dict]) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log=f"Capability forward failed for {upstream_path}")
    try:
        call.authorize_task_read()
        upstream = (
            gateway._proxy_post_json(upstream_path, payload) if payload is not None
            else gateway._proxy_get(upstream_path, {}))
        response, status_code = gateway._build_flask_response(upstream)
        return call.complete(response, status_code, succeeded=200 <= status_code < 400)
    except Exception as exc:
        return call.fail(exc)


def handle_capabilities(gateway: Any) -> Tuple[Response, int]:
    return _forward(gateway, action="read_capabilities", upstream_path="/capabilities", payload=None)


def handle_ccd_resolve(gateway: Any) -> Tuple[Response, int]:
    return _forward(
        gateway, action="resolve_ccd", upstream_path="/ccd/resolve",
        payload=request.get_json(silent=True) or {})
