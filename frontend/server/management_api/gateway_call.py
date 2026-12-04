"""Shared mechanics of one token-authenticated gateway call: access verification, usage
recording on every outcome, and the status-code contract for each failure."""

from __future__ import annotations

import time
from typing import Any, Callable, Optional, Tuple

import requests
from flask import Response, jsonify, request

from management_api.runtime_proxy import RuntimeProxyBusyError

TIMEOUT_MESSAGE = "Upstream runtime request timed out"
INTERNAL_ERROR_MESSAGE = "Internal server error"
ACCESS_UNAVAILABLE_MESSAGE = "Unable to verify access"


class TaskNotFound(Exception):
    pass


class InvalidInput(ValueError):
    pass


class AuthorizationUnavailable(RuntimeError):
    pass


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

    def authorize(self, check: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        self.token = self.verified(check, *args, **kwargs)
        return self.token

    def authorize_task_read(self) -> None:
        self.project_id = self.gateway._read_project_id_from_query()
        self.authorize(self.gateway._authorize_project_read, self.project_id, api_token())

    def task_row(
        self,
        task_id: str,
        lookup: Callable[..., Optional[dict[str, Any]]],
        *,
        missing: Callable[[], Exception] = TaskNotFound,
    ) -> Optional[dict[str, Any]]:
        row = self.verified(lookup, task_id, self.project_id or None)
        if row is None:
            raise missing()
        return row

    def fail(self, exc: Exception) -> Tuple[Response, int]:
        if isinstance(exc, PermissionError):
            return self.gateway._forbidden(str(exc), self.token, self.action, self.started, self.project_id)
        if isinstance(exc, TaskNotFound):
            return self.reject("Task not found", 404)
        if isinstance(exc, InvalidInput):
            return self.reject(str(exc), 400)
        if isinstance(exc, AuthorizationUnavailable):
            self.gateway.logger.exception(self.log, exc_info=exc)
            return self.reject(ACCESS_UNAVAILABLE_MESSAGE, 503)
        if isinstance(exc, requests.Timeout):
            return self.reject(TIMEOUT_MESSAGE, 504)
        if isinstance(exc, RuntimeProxyBusyError):
            return self.reject(str(exc), 429)
        self.gateway.logger.exception(self.log, exc_info=exc)
        return self.reject(self.internal_message, 500)
