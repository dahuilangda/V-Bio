"""Project data for the browser. The gateway turns the caller's session into a short-lived
database identity; row-level security in the database decides which rows that identity reaches."""

from __future__ import annotations

from typing import Any, Dict, Tuple

import requests
from flask import Response, request

from management_api.gateway_call import GatewayCall, NotFound

DATA_RELATIONS = frozenset({
    "app_users",
    "api_token_usage",
    "api_token_usage_daily",
    "project_copilot_messages",
    "project_copilot_states",
    "project_lead_opt_child_tasks",
    "project_shares",
    "project_task_counts",
    "project_task_shares",
    "project_tasks",
    "project_tasks_list",
    "projects",
})
FORWARDED_HEADERS = ("Content-Type", "Prefer", "Range")
RETURNED_HEADERS = ("Content-Type", "Content-Range")


def handle_data_request(gateway: Any, relation: str, *, timeout_seconds: float) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "data", log="Data request failed")
    try:
        token = call.authenticate()
        if not token.is_session:
            raise PermissionError("Data access requires a signed-in session")
        if relation not in DATA_RELATIONS:
            raise NotFound("Unknown data relation")
        forwarded: Dict[str, str] = {name: request.headers[name] for name in FORWARDED_HEADERS if name in request.headers}
        upstream = gateway.auth_service.postgrest.forward(
            request.method,
            relation,
            user_id=token.session_user_id,
            query=request.query_string.decode("utf-8"),
            headers=forwarded,
            body=request.get_data(),
            timeout_seconds=timeout_seconds,
        )
        if upstream.status_code >= 500:
            gateway.logger.warning(
                "Data request %s %s returned %s: %s",
                request.method,
                relation,
                upstream.status_code,
                upstream.text[:500],
            )
        returned = {name: upstream.headers[name] for name in RETURNED_HEADERS if name in upstream.headers}
        response = Response(upstream.content, status=upstream.status_code, headers=returned)
        return call.complete(response, upstream.status_code, succeeded=upstream.ok)
    except requests.Timeout:
        return call.reject("Upstream data request timed out", 504)
    except Exception as exc:
        return call.fail(exc)
