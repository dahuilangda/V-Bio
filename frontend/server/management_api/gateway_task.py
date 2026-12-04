from __future__ import annotations

from typing import Any, Tuple
from urllib.parse import quote

from flask import Response, jsonify, request
from management_api.gateway_call import GatewayCall, InvalidInput, api_token
from management_api.rfd4_consistency import maybe_enrich_view
from management_api.task_files import safe_task_id
from management_api.task_store import terminal_outcomes


def _task_not_in_project() -> PermissionError:
    return PermissionError("Task not found in this project")


def forward_task_read(
    gateway: Any,
    task_id: str,
    upstream_prefix: str,
    action: str,
    *,
    upstream_suffix: str = "",
) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log="Task read forward failed", task_id=task_id)
    try:
        call.authorize_task_read()
        if not call.token.is_platform:
            call.task_row(task_id, gateway.task_store.find_project_task, missing=_task_not_in_project)

        passthrough_query = {key: value for key, value in request.args.items() if key != "project_id"}
        upstream = gateway._proxy_get(f"{upstream_prefix}/{quote(task_id, safe='')}{upstream_suffix}", passthrough_query)
        status_code = int(getattr(upstream, "status_code", 0) or 0)
        if action == "read_results_view" and 200 <= status_code < 300 and call.project_id:
            enriched = maybe_enrich_view(gateway, task_id, call.project_id, upstream)
            if enriched is not None:
                return call.complete(
                    Response(enriched, status=status_code, content_type="application/zip"), status_code, succeeded=True
                )
        response, status_code = gateway._build_flask_response(upstream)
        return call.complete(response, status_code, succeeded=200 <= status_code < 400)
    except Exception as exc:
        return call.fail(exc)


def forward_task_status_stubs(gateway: Any) -> Tuple[Response, int]:
    return _forward_task_status(gateway, action="read_status_stubs", upstream_path="/status/stubs", result_key="stubs")


def forward_task_status_batch(gateway: Any) -> Tuple[Response, int]:
    return _forward_task_status(
        gateway, action="read_status_batch", upstream_path="/status/batch", result_key="statuses", reconcile=True
    )


def _forward_task_status(
    gateway: Any, *, action: str, upstream_path: str, result_key: str, reconcile: bool = False
) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log=f"Task status forward failed for {upstream_path}")
    try:
        call.authorize_task_read()
        payload = request.get_json(silent=True) or {}
        task_ids_input = payload.get("task_ids")
        if not isinstance(task_ids_input, list):
            raise InvalidInput("task_ids must be a list")
        task_ids = list(dict.fromkeys(str(item or "").strip() for item in task_ids_input if str(item or "").strip()))
        if any(safe_task_id(task_id) is None for task_id in task_ids):
            raise InvalidInput("Invalid task_id.")
        if not task_ids:
            return call.complete(jsonify({result_key: []}), 200, succeeded=True)

        if not call.token.is_platform:
            found_by_task_id = call.verified(gateway.task_store.find_project_tasks, task_ids, call.project_id)
            if any(task_id not in found_by_task_id for task_id in task_ids):
                raise PermissionError("One or more tasks were not found in this project")

        upstream = gateway._proxy_post_json(upstream_path, {"task_ids": task_ids})
        response, status_code = gateway._build_flask_response(upstream)
        succeeded = 200 <= status_code < 400
        if succeeded and reconcile:
            # 服务端对账: 运行时已终态而行未推进的(页面没开着/经 API 直提),
            # 在任意一次状态轮询时自愈。仅处理明确终态, 失败不影响读取。
            try:
                terminal = terminal_outcomes((upstream.json() or {}).get("statuses", []))
                if terminal:
                    gateway.task_store.reconcile_terminal_rows(call.project_id, terminal)
            except Exception:
                gateway.logger.debug("task state reconcile failed", exc_info=True)
        return call.complete(response, status_code, succeeded=succeeded)
    except Exception as exc:
        return call.fail(exc)


def cancel_or_delete_task(gateway: Any, task_id: str) -> Tuple[Response, int]:
    require_delete = (request.args.get("operation_mode") or "cancel").strip().lower() == "delete"
    action = "delete_task" if require_delete else "cancel_task"
    call = GatewayCall(gateway, action, log="Cancel/Delete forward failed", task_id=task_id)
    try:
        call.project_id = gateway._read_project_id_from_query()
        call.authorize(gateway._authorize_task_action, call.project_id, api_token(), require_delete=require_delete)

        # Project tokens always carry a non-empty project_id; the platform token without one
        # mirrors forward_task_read and skips the project-scoped lookup (the runtime task row
        # is the authority).
        task_row = None
        if call.project_id:
            task_row = call.task_row(task_id, gateway.task_store.find_project_task, missing=_task_not_in_project)

        passthrough_query = {
            key: value for key, value in request.args.items() if key not in {"project_id", "operation_mode"}
        }
        upstream = gateway._proxy_delete(f"/tasks/{quote(task_id, safe='')}", passthrough_query)
        response, status_code = gateway._build_flask_response(upstream)

        succeeded = 200 <= status_code < 300
        if succeeded and task_row is not None:
            # The upstream action already happened — a transient store failure here must not
            # report 500 (the client would retry a cancel that succeeded) or leave the row
            # stuck at its old state silently; log it and still return the upstream outcome.
            try:
                if require_delete:
                    gateway.task_store.delete_task_row(task_row["id"])
                else:
                    gateway.task_store.mark_task_cancelled(task_row["id"])
            except Exception as exc:  # noqa: BLE001
                gateway.logger.warning(
                    "Upstream %s for task %s succeeded but the local task row update failed: %s",
                    "delete" if require_delete else "cancel",
                    task_id,
                    exc,
                )

        return call.complete(response, status_code, succeeded=succeeded)
    except Exception as exc:
        return call.fail(exc)
