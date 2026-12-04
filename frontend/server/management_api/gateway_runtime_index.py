"""Project-scoped runtime index forward (F1 hardening).

`/tasks/runtime_index` on the runtime backend is GLOBAL (every worker's tasks across all
projects). The SPA only ever consumes the intersection with its own project's rows, so the
gateway serves a project-filtered view behind the caller's project-bound token — a project
token must not learn other tenants' task ids.

"""
from __future__ import annotations

from typing import Any, Tuple

from flask import Response, jsonify, request

from management_api.gateway_call import GatewayCall
from management_api.gateway_quick_forward import authorize_quick


def handle_tasks_runtime_index(gateway: Any) -> Tuple[Response, int]:
    """Runtime worker index filtered to the caller's project (token-authenticated)."""
    call = GatewayCall(gateway, "read_tasks_runtime_index", log="Runtime index forward failed")
    try:
        project_id = str(request.args.get("project_id") or "").strip() or None
        call.project_id = project_id
        authorize_quick(gateway, call, project_id, require_submit=False)

        upstream = gateway._proxy_get("/tasks/runtime_index", {})
        if not 200 <= upstream.status_code < 300:
            response, status = gateway._build_flask_response(upstream)
            return call.complete(response, status, succeeded=False)
        try:
            payload = upstream.json()
        except ValueError:
            return call.reject("Runtime returned an invalid runtime index.", 502)

        if call.project_id:
            # Only ids this project owns may cross the gateway (upstream field names:
            # active_task_ids / reserved_task_ids / scheduled_task_ids).
            known_ids = set(gateway.task_store.list_project_task_ids(call.project_id))
            payload = {
                field: [tid for tid in _id_list(payload.get(field)) if tid in known_ids]
                for field in ("active_task_ids", "reserved_task_ids", "scheduled_task_ids")
            }
        # else: the trusted platform caller (shared runtime token, not project-bound) gets
        # the full index — the same view it had before the runtime moved behind the gateway.
        return call.complete(jsonify(payload), 200, succeeded=True)
    except Exception as exc:
        return call.fail(exc)


def _id_list(value: Any) -> list:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item or "").strip()]
