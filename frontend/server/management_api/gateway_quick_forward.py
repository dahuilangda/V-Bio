from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

import requests
from flask import Response, request
from management_api.gateway_call import GatewayCall, api_token


def _remember_task_alias_from_response(gateway: Any, project_id: Optional[str], upstream: requests.Response) -> None:
    normalized_project_id = str(project_id or "").strip()
    if not normalized_project_id:
        return
    if not (200 <= int(upstream.status_code or 0) < 300):
        return
    content_type = str(upstream.headers.get("Content-Type") or "").lower()
    if "json" not in content_type:
        return
    try:
        payload = upstream.json()
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    task_id = str(payload.get("task_id") or payload.get("taskId") or "").strip()
    if not task_id:
        return
    gateway.task_store.remember_task_alias(normalized_project_id, task_id)


def authorize_quick(gateway: Any, call: GatewayCall, project_id: Optional[str], *, require_submit: bool) -> None:
    call.authorize(
        gateway._authorize_quick_project_action, api_token(), project_id, require_submit=require_submit
    )
    call.project_id = project_id or call.token.project_id


def _finish_quick(gateway: Any, call: GatewayCall, upstream: requests.Response, *, success_below: int) -> Tuple[Response, int]:
    _remember_task_alias_from_response(gateway, call.project_id, upstream)
    response, status_code = gateway._build_flask_response(upstream)
    return call.complete(response, status_code, succeeded=status_code < success_below)


def validate_tasks_excel_export(gateway: Any, call: GatewayCall, payload: Dict[str, Any]) -> None:
    """The export lists the task rows the client sends and reads their result archives,
    so every row must name a task the caller may reach."""
    task_ids = [
        task_id for task_id in
        (str((row or {}).get("task_id") or "").strip() for row in payload.get("tasks") or [] if isinstance(row, dict))
        if task_id
    ]
    if task_ids:
        call.tasks(task_ids)


def forward_quick_json(
    gateway: Any,
    upstream_path: str,
    action: str,
    *,
    require_submit: bool = False,
    validate_payload: Optional[Callable[[Any, GatewayCall, Dict[str, Any]], None]] = None,
) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log="Quick JSON forward failed")
    try:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            payload = {}
        project_id = str(payload.get("project_id") or request.args.get("project_id") or "").strip() or None
        call.project_id = project_id
        authorize_quick(gateway, call, project_id, require_submit=require_submit)
        if validate_payload is not None:
            validate_payload(gateway, call, payload)

        upstream_payload = dict(payload)
        upstream_payload.pop("project_id", None)

        return _finish_quick(gateway, call, gateway._proxy_post_json(upstream_path, upstream_payload, submitter=call.token.user_id), success_below=300)
    except Exception as exc:
        return call.fail(exc)


def forward_quick_multipart(
    gateway: Any,
    upstream_path: str,
    action: str,
    *,
    require_submit: bool = False,
) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log="Quick multipart forward failed")
    try:
        project_id = str(request.form.get("project_id") or request.args.get("project_id") or "").strip() or None
        call.project_id = project_id
        authorize_quick(gateway, call, project_id, require_submit=require_submit)

        return _finish_quick(gateway, call, gateway._proxy_multipart(upstream_path, submitter=call.token.user_id), success_below=300)
    except Exception as exc:
        return call.fail(exc)


def forward_quick_get(gateway: Any, upstream_path: str, action: str) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log="Quick GET forward failed")
    try:
        project_id = str(request.args.get("project_id") or "").strip() or None
        call.project_id = project_id
        authorize_quick(gateway, call, project_id, require_submit=False)

        passthrough_query = {key: value for key, value in request.args.items() if key != "project_id"}
        return _finish_quick(gateway, call, gateway._proxy_get(upstream_path, passthrough_query, submitter=call.token.user_id), success_below=400)
    except Exception as exc:
        return call.fail(exc)
