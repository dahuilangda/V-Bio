from __future__ import annotations

import itertools
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional, Tuple

from flask import Response, request

from management_api.gateway_call import GatewayCall, api_token
from management_api.task_snapshot import (
    TASK_INPUT_OPTIONS_KEY,
    build_affinity_task_snapshot,
    build_prediction_task_snapshot_from_yaml,
    read_task_name,
    read_task_summary,
)

_snapshot_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="vbio-snapshot")
_SNAPSHOT_QUEUE_MAX_ENTRIES = 512
_snapshot_queue_slots = threading.BoundedSemaphore(_SNAPSHOT_QUEUE_MAX_ENTRIES)
_snapshot_dropped = itertools.count()


def _persist_submit_snapshot_bounded(**snapshot_kwargs: Any) -> None:
    try:
        _persist_submit_snapshot_async(**snapshot_kwargs)
    finally:
        _snapshot_queue_slots.release()


def _build_submit_snapshot(gateway: Any, upstream_path: str) -> Dict[str, Any]:
    if upstream_path == "/predict":
        return build_prediction_task_snapshot_from_yaml(request, gateway.logger)
    return build_affinity_task_snapshot(request, upstream_path)


def _persist_submit_snapshot_async(
    gateway: Any,
    *,
    project_id: str,
    task_id: str,
    task_name: str,
    task_summary: str,
    backend: str,
    seed: Optional[int],
    extra_snapshot_payload: Dict[str, Any],
) -> None:
    try:
        gateway.task_store.insert_snapshot(
            project_id=project_id,
            task_id=task_id,
            task_name=task_name,
            task_summary=task_summary,
            backend=backend,
            seed=seed,
            extra_payload=extra_snapshot_payload,
        )
    except Exception as exc:  # noqa: BLE001
        gateway.logger.warning(
            "Failed to persist API submit snapshot for task %s in project %s: %s",
            task_id,
            project_id,
            exc,
        )


def forward_submit(gateway: Any, upstream_path: str, action: str) -> Tuple[Response, int]:
    call = GatewayCall(gateway, action, log="Submit forward failed")
    try:
        call.authenticate()
        call.project_id = gateway._read_project_id_from_form()
        call.authorize(gateway._authorize_submit, call.project_id, api_token())
        backend = gateway._task_backend_label(request.form.get("backend", ""))
        extra_snapshot_payload = _build_submit_snapshot(gateway, upstream_path)
        task_id: Optional[str] = None
        seed: Optional[int] = None
        msa_mode: Optional[str] = None

        upstream = gateway._proxy_multipart(upstream_path, submitter=call.token.user_id)
        response, status_code = gateway._build_flask_response(upstream)

        succeeded = 200 <= status_code < 300
        if succeeded:
            try:
                payload = upstream.json()
                task_id = str(payload.get("task_id") or "").strip() or None
                seed = payload.get("seed")
                msa_mode = payload.get("msa_mode")
            except Exception:  # noqa: BLE001
                task_id = None

            if task_id:
                call.task_id = task_id
                task_name = read_task_name(request, task_id)
                task_summary = read_task_summary(request)
                if msa_mode:
                    properties = extra_snapshot_payload.setdefault("properties", {})
                    properties.setdefault(TASK_INPUT_OPTIONS_KEY, {})["msaMode"] = msa_mode
                gateway.task_store.remember_task_alias(call.project_id, task_id)
                snapshot_kwargs = {
                    "gateway": gateway,
                    "project_id": call.project_id,
                    "task_id": task_id,
                    "task_name": task_name,
                    "task_summary": task_summary,
                    "backend": backend,
                    "seed": seed,
                    "extra_snapshot_payload": extra_snapshot_payload,
                }
                try:
                    if _snapshot_queue_slots.acquire(blocking=False):
                        try:
                            _snapshot_executor.submit(_persist_submit_snapshot_bounded, **snapshot_kwargs)
                        except RuntimeError:
                            _snapshot_queue_slots.release()
                            _persist_submit_snapshot_async(**snapshot_kwargs)
                    else:
                        dropped = next(_snapshot_dropped) + 1
                        if dropped == 1 or dropped % 200 == 0:
                            gateway.logger.warning(
                                "Snapshot queue saturated; dropped %d snapshot(s) so far", dropped
                            )
                except Exception:  # noqa: BLE001 — 快照失败不得影响提交
                    gateway.logger.exception("Submit snapshot persistence failed")

        return call.complete(response, status_code, succeeded=succeeded)
    except Exception as exc:
        return call.fail(exc)
