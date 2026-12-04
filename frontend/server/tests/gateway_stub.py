"""A gateway double for route tests: the caller is a signed-in session that owns whatever
it asks for. Tests about reachability pass their own task_store and task_access."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest import mock

from flask import jsonify
from management_api.auth_service import PLATFORM_TOKEN_CONTEXT


def gateway(task_store: Any, task_access=None, *, project_id: str = "") -> SimpleNamespace:
    auth_service = SimpleNamespace(
        ensure_project_exists=lambda project_id_: None,
        validate_token=lambda token: PLATFORM_TOKEN_CONTEXT,
        task_access=task_access or (lambda user_id, row, write=False: "owner"),
    )
    return SimpleNamespace(
        task_store=task_store,
        auth_service=auth_service,
        logger=mock.Mock(),
        _read_project_id_from_query=lambda: project_id,
        _read_project_id_from_form=lambda: project_id,
        _authorize_project_read=lambda pid, token: PLATFORM_TOKEN_CONTEXT,
        _authorize_submit=lambda pid, token: PLATFORM_TOKEN_CONTEXT,
        _authorize_task_action=lambda pid, token, require_delete: PLATFORM_TOKEN_CONTEXT,
        _record_usage=mock.Mock(),
        _forbidden=lambda message, token, action, started, pid: (jsonify({"error": message}), 403),
    )
