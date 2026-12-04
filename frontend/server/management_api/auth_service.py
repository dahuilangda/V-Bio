from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from flask import has_request_context, request

from management_api.postgrest_client import PostgrestClient


class UnauthorizedError(PermissionError):
    """No signed-in session came with the request, or the one that came may not be used."""


def has_session() -> bool:
    return has_request_context() and bool((request.headers.get("X-VBio-Session") or "").strip())


@dataclass
class TokenContext:
    token_id: str
    user_id: str
    name: str
    project_id: Optional[str]
    allow_submit: bool
    allow_delete: bool
    allow_cancel: bool
    session_user_id: Optional[str] = None

    @property
    def is_session(self) -> bool:
        """A signed-in user rather than an API token: the request is authorized within the
        projects and tasks that user can reach."""
        return self.token_id == "session"


# A stand-in for a signed-in caller, for code that is tested without resolving a session.
SESSION_TOKEN_CONTEXT = TokenContext(
    token_id="session",
    user_id="session",
    name="signed-in session",
    project_id=None,
    allow_submit=True,
    allow_delete=True,
    allow_cancel=True,
)


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class AuthService:
    def __init__(
        self,
        postgrest: PostgrestClient,
        *,
        session_resolver: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
    ) -> None:
        self.postgrest = postgrest
        self._session_resolver = session_resolver
        self._token_cache: dict = {}
        self._session_cache: dict = {}
        self._access_cache: dict = {}
        self._cache_lock = threading.Lock()

    TOKEN_CACHE_TTL_SECONDS = 30.0

    def validate_token(self, token_plain: str) -> TokenContext:
        if has_session():
            return self._session_context()
        if not token_plain:
            raise UnauthorizedError("Missing X-API-Token header")

        token_hash = hashlib.sha256(token_plain.encode("utf-8")).hexdigest()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._token_cache.get(token_hash)
            if cached is not None:
                ctx, expires_at = cached
                if now < expires_at:
                    return ctx
                self._token_cache.pop(token_hash, None)

        rows = self.postgrest.request(
            "GET",
            "api_tokens",
            query={
                "select": "id,user_id,name,project_id,allow_submit,allow_delete,allow_cancel,is_active,revoked_at,expires_at",
                "token_hash": f"eq.{token_hash}",
                "limit": "1",
            },
        )
        if not rows:
            raise PermissionError("Invalid API token")

        row = rows[0]
        if not bool(row.get("is_active", False)):
            raise PermissionError("API token is inactive")
        if row.get("revoked_at"):
            raise PermissionError("API token was revoked")

        expires_at = _parse_iso(row.get("expires_at"))
        if expires_at and expires_at <= datetime.now(timezone.utc):
            raise PermissionError("API token expired")

        context = TokenContext(
            token_id=str(row.get("id") or ""),
            user_id=str(row.get("user_id") or ""),
            name=str(row.get("name") or ""),
            project_id=str(row.get("project_id") or "").strip() or None,
            allow_submit=bool(row.get("allow_submit", False)),
            allow_delete=bool(row.get("allow_delete", False)),
            allow_cancel=bool(row.get("allow_cancel", False)),
        )
        with self._cache_lock:
            self._token_cache[token_hash] = (
                context, time.monotonic() + self.TOKEN_CACHE_TTL_SECONDS)
            if len(self._token_cache) > 2048:
                for stale in list(self._token_cache)[:512]:
                    self._token_cache.pop(stale, None)
        return context

    def _cached(self, cache: dict, key: Any, compute: Callable[[], Any]) -> Any:
        now = time.monotonic()
        with self._cache_lock:
            cached = cache.get(key)
            if cached is not None and now < cached[1]:
                return cached[0]
        value = compute()
        with self._cache_lock:
            cache[key] = (value, now + self.TOKEN_CACHE_TTL_SECONDS)
            if len(cache) > 8192:
                for stale in list(cache)[:4096]:
                    cache.pop(stale, None)
        return value

    def _session_context(self) -> TokenContext:
        session_token = (request.headers.get("X-VBio-Session") or "").strip()
        if not session_token:
            raise UnauthorizedError("Sign in to continue")
        if self._session_resolver is None:
            raise RuntimeError("Session resolution is not configured")

        def active_user_id() -> str:
            try:
                user = self._session_resolver(session_token) or {}
            except PermissionError as exc:
                raise UnauthorizedError(str(exc)) from exc
            user_id = str(user.get("id") or "").strip()
            if not user_id or user.get("deleted_at"):
                raise UnauthorizedError("This account is no longer active")
            return user_id

        key = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
        user_id = self._cached(self._session_cache, key, active_user_id)
        return TokenContext(
            token_id="session",
            user_id=user_id,
            name="signed-in session",
            project_id=None,
            allow_submit=True,
            allow_delete=True,
            allow_cancel=True,
            session_user_id=user_id,
        )

    @staticmethod
    def _share_level(row: Dict[str, Any]) -> str:
        return "editor" if str(row.get("access_level") or "").strip().lower() == "editor" else "viewer"

    def _project_standing(self, user_id: str, project_id: str) -> Tuple[bool, Optional[str]]:
        """Whether the project is live, and the user's standing in it."""
        projects = self.postgrest.request(
            "GET", "projects",
            query={"select": "user_id", "id": f"eq.{project_id}", "deleted_at": "is.null", "limit": "1"},
        )
        if not projects:
            return False, None
        if str(projects[0].get("user_id") or "").strip() == user_id:
            return True, "owner"
        shares = self.postgrest.request(
            "GET", "project_shares",
            query={"select": "access_level", "project_id": f"eq.{project_id}", "user_id": f"eq.{user_id}", "limit": "1"},
        )
        return True, self._share_level(shares[0]) if shares else None

    def _project(self, user_id: str, project_id: str) -> Tuple[bool, Optional[str]]:
        return self._cached(self._access_cache, ("project", user_id, project_id), lambda: self._project_standing(user_id, project_id))

    def project_access(self, user_id: str, project_id: str) -> Optional[str]:
        """The user's standing in a project: owner, editor or viewer; None without access."""
        _, level = self._project(user_id, project_id)
        return level

    def task_access(self, user_id: str, task_row: Optional[Dict[str, Any]], *, write: bool = False) -> Optional[str]:
        """The user's standing on one task: through its project, or a share on the task itself.
        A project viewer's read access is settled by the project; only a change to the task
        consults a share on the task, and a share grants nothing once its project is deleted."""
        if not task_row:
            return None
        project_id = str(task_row.get("project_id") or "").strip()
        live, level = self._project(user_id, project_id) if project_id else (False, None)
        if level in ("owner", "editor") or (level == "viewer" and not write):
            return level
        row_id = str(task_row.get("id") or "").strip()
        if row_id and live:
            level = self._cached(self._access_cache, ("task", user_id, row_id), lambda: self._task_standing(user_id, row_id)) or level
        return level

    def _task_standing(self, user_id: str, task_row_id: str) -> Optional[str]:
        shares = self.postgrest.request(
            "GET", "project_task_shares",
            query={"select": "access_level", "project_task_id": f"eq.{task_row_id}", "user_id": f"eq.{user_id}", "limit": "1"},
        )
        return self._share_level(shares[0]) if shares else None

    def require_project_access(self, token: TokenContext, project_id: str, *, write: bool) -> None:
        if not token.is_session:
            return
        user_id = str(token.session_user_id or "").strip()
        if not user_id:
            raise UnauthorizedError("Sign in to continue")
        level = self.project_access(user_id, project_id)
        if level is None:
            raise PermissionError("You do not have permission to access this project")
        if write and level == "viewer":
            raise PermissionError("You do not have permission to edit this project")

    def _live_project_ids(self, candidates: Set[str]) -> set:
        live: set = set()
        for chunk in _chunks(sorted(candidates)):
            found = self.postgrest.request(
                "GET", "projects",
                query={"select": "id", "id": f"in.({','.join(chunk)})", "deleted_at": "is.null", "limit": "10000"},
            ) or []
            live.update(str(row.get("id")) for row in found if row.get("id"))
        return live

    def accessible_task_ids(self, user_id: str) -> set:
        """Ids of the tasks the user may read: every task of the live projects they own or are
        shared into, plus the tasks shared with them individually in live projects."""

        def scope() -> Tuple[List[str], List[str]]:
            owned = self.postgrest.request(
                "GET", "projects",
                query={"select": "id", "user_id": f"eq.{user_id}", "deleted_at": "is.null", "limit": "10000"},
            ) or []
            shared = self.postgrest.request(
                "GET", "project_shares", query={"select": "project_id", "user_id": f"eq.{user_id}", "limit": "10000"},
            ) or []
            candidates = {str(row.get("id")) for row in owned if row.get("id")}
            candidates.update(str(row.get("project_id")) for row in shared if row.get("project_id"))
            tasks = self.postgrest.request(
                "GET", "project_task_shares",
                query={"select": "project_task_id", "user_id": f"eq.{user_id}", "limit": "10000"},
            ) or []
            return sorted(self._live_project_ids(candidates)), sorted({str(row.get("project_task_id")) for row in tasks if row.get("project_task_id")})

        def task_rows(column: str, values: List[str]) -> List[Dict[str, Any]]:
            rows: List[Dict[str, Any]] = []
            for chunk in _chunks(values):
                rows.extend(self.postgrest.request(
                    "GET", "project_tasks",
                    query={"select": "task_id,project_id", column: f"in.({','.join(chunk)})", "task_id": "neq.", "limit": "10000"},
                ) or [])
            return rows

        projects, shared_rows = self._cached(self._access_cache, ("scope", user_id), scope)
        reachable = set(projects)
        shared_tasks = task_rows("id", shared_rows)
        reachable.update(self._live_project_ids({str(row.get("project_id")) for row in shared_tasks if row.get("project_id")}))
        ids = {str(row.get("task_id")) for row in task_rows("project_id", projects) + shared_tasks
               if row.get("task_id") and str(row.get("project_id")) in reachable}
        return ids

    def ensure_project_exists(self, project_id: str) -> None:
        rows = self.postgrest.request(
            "GET",
            "projects",
            query={
                "select": "id",
                "id": f"eq.{project_id}",
                "deleted_at": "is.null",
                "limit": "1",
            },
        )
        if not rows:
            raise PermissionError("Unknown project_id; create project in V-Bio web first")

    def require_token_table_access(self) -> None:
        try:
            self.postgrest.request("GET", "api_tokens", query={"select": "id", "limit": "1"})
        except RuntimeError as exc:
            raise RuntimeError(
                f"PostgREST refused to read api_tokens ({exc}); check PGRST_JWT_SECRET "
                "in the management API environment."
            ) from exc

    def authorize_submit(self, project_id: str, token_plain: str) -> TokenContext:
        token = self.validate_token(token_plain)
        if token.is_session:
            self.require_project_access(token, project_id, write=True)
            return token
        if not token.allow_submit:
            raise PermissionError("This token does not allow submit")
        if not token.project_id:
            raise PermissionError("This token is not bound to a project")
        if token.project_id != project_id:
            raise PermissionError("Token project_id does not match submitted project_id")
        self.ensure_project_exists(project_id)
        return token

    def authorize_task_action(self, project_id: str, token_plain: str, *, require_delete: bool) -> TokenContext:
        token = self.validate_token(token_plain)
        if token.is_session:
            return token
        if require_delete:
            if not token.allow_delete:
                raise PermissionError("This token does not allow delete")
        else:
            if not token.allow_cancel:
                raise PermissionError("This token does not allow cancel")
        if not token.project_id:
            raise PermissionError("This token is not bound to a project")
        if token.project_id != project_id:
            raise PermissionError("Token project_id does not match request project_id")
        return token

    def authorize_project_read(self, project_id: str, token_plain: str) -> TokenContext:
        token = self.validate_token(token_plain)
        if token.is_session:
            return token
        if not token.project_id:
            raise PermissionError("This token is not bound to a project")
        if token.project_id != project_id:
            raise PermissionError("Token project_id does not match request project_id")
        return token

    def authorize_quick_project_action(
        self,
        token_plain: str,
        project_id: Optional[str],
        *,
        require_submit: bool,
    ) -> TokenContext:
        token = self.validate_token(token_plain)
        if token.is_session:
            if project_id:
                self.require_project_access(token, project_id, write=require_submit)
            return token
        if require_submit and not token.allow_submit:
            raise PermissionError("This token does not allow submit")
        if not token.project_id:
            raise PermissionError("This token is not bound to a project")
        if project_id and token.project_id != project_id:
            raise PermissionError("Token project_id does not match request project_id")
        if project_id:
            self.ensure_project_exists(project_id)
        return token


def _chunks(values: Sequence[str], size: int = 100) -> List[List[str]]:
    return [list(values[index:index + size]) for index in range(0, len(values), size)]
