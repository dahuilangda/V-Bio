"""Shared mechanics of one token-authenticated gateway call: access verification, usage
recording on every outcome, and the status-code contract for each failure."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from flask import Response, jsonify, request

from management_api.auth_service import UnauthorizedError
from management_api.runtime_proxy import RuntimeProxyBusyError

TIMEOUT_MESSAGE = "Upstream runtime request timed out"
INTERNAL_ERROR_MESSAGE = "Internal server error"
ACCESS_UNAVAILABLE_MESSAGE = "Unable to verify access"


class NotFound(LookupError):
    """The addressed resource does not exist."""


class TaskNotFound(NotFound):
    pass


class InvalidInput(ValueError):
    pass


class AuthorizationUnavailable(RuntimeError):
    pass


NOT_IN_PROJECT_MESSAGE = "Task not found in this project"


def api_token() -> str:
    return (request.headers.get("X-API-Token") or "").strip()


class GatewayCall:
    def __init__(
        self,
        gateway: Any,
        action: str,
        *,
        log: str,
        task_id: Optional[str] = None,
        internal_message: str = INTERNAL_ERROR_MESSAGE,
    ) -> None:
        self.gateway = gateway
        self.action = action
        self.log = log
        self.internal_message = internal_message
        self.task_id = task_id
        self.started = time.perf_counter()
        self.token: Any = None
        self.project_id: Optional[str] = None

    def record(self, status_code: int, succeeded: bool) -> None:
        self.gateway._record_usage(
            self.token,
            action=self.action,
            status_code=status_code,
            succeeded=succeeded,
            started_at=self.started,
            project_id=self.project_id,
            task_id=self.task_id,
        )

    def reject(self, message: str, status_code: int, *, headers: Optional[dict[str, str]] = None) -> Tuple[Response, int]:
        self.record(status_code, False)
        response = jsonify({"error": message})
        for name, value in (headers or {}).items():
            response.headers[name] = value
        return response, status_code

    def complete(self, response: Any, status_code: int, *, succeeded: bool) -> Tuple[Any, int]:
        self.record(status_code, succeeded)
        return response, status_code

    def verified(self, check: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return check(*args, **kwargs)
        except (PermissionError, TaskNotFound):
            raise
        except Exception as exc:
            raise AuthorizationUnavailable() from exc

    def authenticate(self) -> Any:
        """Validates the credentials alone, so a caller is refused before its input is read."""
        if self.token is None:
            self.token = self.verified(self.gateway.auth_service.validate_token, api_token())
        return self.token

    def authorize(self, check: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        self.token = self.verified(check, *args, **kwargs)
        return self.token

    def project_id_from_query(self) -> str:
        """Reads project_id once the caller is authenticated, so a request without credentials
        is refused before its query is inspected."""
        self.authenticate()
        return self.gateway._read_project_id_from_query()

    def authorize_task_read(self) -> None:
        self.project_id = self.project_id_from_query()
        self.authorize(self.gateway._authorize_project_read, self.project_id, api_token())

    def task(self, task_id: str, *, write: bool = False) -> dict[str, Any]:
        """The row of a task the caller may reach. An API token is scoped to its project; a
        signed-in session to the projects and tasks it has been given access to."""
        if not self.token.is_session:
            row = self.verified(self.gateway.task_store.find_project_task, task_id, self.project_id)
            if row is None:
                raise PermissionError(NOT_IN_PROJECT_MESSAGE)
            return row
        row = self.verified(self.gateway.task_store.get_task_scope, task_id, self.project_id or None)
        self.require_task_access(row, write=write)
        return row

    def tasks(self, task_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Rows of the given tasks keyed by task id. The whole batch is rejected when the
        caller cannot reach one of them."""
        if not self.token.is_session:
            rows = self.verified(self.gateway.task_store.find_project_tasks, task_ids, self.project_id)
            if any(task_id not in rows for task_id in task_ids):
                raise PermissionError("One or more tasks were not found in this project")
            return rows
        rows = self.verified(self.gateway.task_store.get_tasks_by_ids, task_ids)
        access = self.gateway.auth_service.task_access
        if any(access(self.token.session_user_id, rows.get(task_id)) is None for task_id in task_ids):
            raise TaskNotFound()
        return rows

    def require_task_access(self, row: Optional[dict[str, Any]], *, write: bool = False) -> None:
        if row is None:
            raise TaskNotFound()
        if not self.token.is_session:
            return
        level = self.gateway.auth_service.task_access(self.token.session_user_id, row, write=write)
        if level is None:
            raise TaskNotFound()
        if write and level == "viewer":
            raise PermissionError("You do not have permission to edit this task")

    def fail(self, exc: Exception) -> Tuple[Response, int]:
        if isinstance(exc, UnauthorizedError):
            return self.reject(str(exc), 401)
        if isinstance(exc, PermissionError):
            return self.gateway._forbidden(str(exc), self.token, self.action, self.started, self.project_id)
        if isinstance(exc, TaskNotFound):
            return self.reject("Task not found", 404)
        if isinstance(exc, NotFound):
            return self.reject(str(exc), 404)
        if isinstance(exc, InvalidInput):
            return self.reject(str(exc), 400)
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return self.reject(str(exc), status)
        if isinstance(exc, AuthorizationUnavailable):
            self.gateway.logger.exception(self.log, exc_info=exc)
            return self.reject(ACCESS_UNAVAILABLE_MESSAGE, 503)
        if isinstance(exc, requests.Timeout):
            return self.reject(TIMEOUT_MESSAGE, 504)
        if isinstance(exc, RuntimeProxyBusyError):
            return self.reject(str(exc), 429)
        self.gateway.logger.exception(self.log, exc_info=exc)
        return self.reject(self.internal_message, 500)
