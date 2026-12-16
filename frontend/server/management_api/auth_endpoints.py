from __future__ import annotations

import hashlib
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from flask import jsonify, request

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _server_helpers():
    import vbio_management_api as server

    return server


SAFE_USER_FIELDS = ("id", "username", "name", "email", "avatar_url", "is_admin", "deleted_at", "created_at", "last_login_at")


def _reject_stale_session(user: Dict[str, Any], claims: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if user.get("deleted_at") or _server_helpers()._session_stale_for_user(claims, user):
        return None
    return user


def _parse_uuid(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return None


def _postgrest_ilike_pattern(query_text: str) -> Optional[str]:
    cleaned = query_text.lower().replace("*", "").strip()
    if not cleaned:
        return None
    escaped = (
        cleaned.replace("\\", "\\\\\\\\")
        .replace('"', '\\"')
        .replace("%", "\\\\%")
        .replace("_", "\\\\_")
    )
    return f'"*{escaped}*"'


def _user_can_manage_project_tokens(postgrest: Any, user: Dict[str, Any], project: Dict[str, Any]) -> bool:
    if str(project.get("user_id") or "") == str(user.get("id") or ""):
        return True
    if bool(user.get("is_admin")) or _server_helpers()._is_super_admin(
        str(user.get("username") or ""), str(user.get("email") or "")
    ):
        return True
    shares = postgrest.request(
        "GET",
        "project_shares",
        query={
            "project_id": f"eq.{project['id']}",
            "user_id": f"eq.{user['id']}",
            "access_level": "eq.editor",
            "select": "id",
            "limit": "1",
        },
    )
    return bool(shares)


def resolve_session_user(token: str) -> Optional[Dict[str, Any]]:
    """The active user behind a management session, or None when it may not be used."""
    server = _server_helpers()
    claims = server._verify_management_session(token, allow_refresh=True, require_super_admin=False)
    user = server._find_user_by_id(str(claims.get("sub") or ""))
    if not user or user.get("deleted_at") or server._session_stale_for_user(claims, user):
        return None
    return user


def _session_user(postgrest) -> Optional[Dict[str, Any]]:
    """Resolve the caller's app_user row from the X-VBio-Session header (or None)."""
    token = (request.headers.get("X-VBio-Session") or "").strip()
    try:
        claims = _server_helpers()._verify_management_session(token, allow_refresh=True, require_super_admin=False)
    except Exception:
        return None
    if not claims:
        return None
    user_id = str(claims.get("sub") or "").strip()
    username = str(claims.get("username") or "").strip()
    if user_id:
        rows = postgrest.request("GET", "app_users", query={"id": f"eq.{user_id}", "limit": "1"})
        if rows:
            return _reject_stale_session(rows[0], claims)
    if username:
        rows = postgrest.request("GET", "app_users", query={"username": f"eq.{username}", "limit": "1"})
        if rows:
            return _reject_stale_session(rows[0], claims)
    return None


def _safe(user: Dict[str, Any]) -> Dict[str, Any]:
    return {key: user.get(key) for key in SAFE_USER_FIELDS if key in user}


def _unauthorized() -> Tuple[Any, int]:
    return jsonify({"error": "Management session required."}), 401


def handle_register(gateway) -> Tuple[Any, int]:
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username") or "").strip().lower()
    password = str(payload.get("password") or "")
    name = str(payload.get("name") or username).strip() or username
    email = str(payload.get("email") or "").strip().lower() or None
    if email and not _EMAIL_RE.match(email):
        return jsonify({"error": "Invalid email address."}), 400

    if not username or len(username) < 2:
        return jsonify({"error": "Username must be at least 2 characters."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters."}), 400

    postgrest = gateway.auth_service.postgrest
    if postgrest.request("GET", "app_users", query={"username": f"eq.{username}", "select": "id", "limit": "1"}):
        return jsonify({"error": "Username already exists."}), 409
    if email and postgrest.request("GET", "app_users", query={"email": f"eq.{email}", "select": "id", "limit": "1"}):
        return jsonify({"error": "Email already registered."}), 409

    password_hash = _server_helpers()._hash_password_scrypt(password)
    is_admin = _server_helpers()._is_super_admin(username, email)
    created = postgrest.request(
        "POST",
        "app_users",
        payload={"username": username, "name": name, "email": email, "password_hash": password_hash, "is_admin": is_admin},
        query={"select": "id,username,name,email,is_admin"},
        headers={"Prefer": "return=representation"},
    )
    if not created:
        return jsonify({"error": "Failed to create the account."}), 500
    return jsonify({"user": _safe(created[0])}), 201


def handle_me(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    return jsonify({"user": _safe(user)}), 200


def handle_update_profile(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    payload = request.get_json(silent=True) or {}
    patch: Dict[str, Any] = {}
    for field in ("name", "avatar_url"):
        value = payload.get(field)
        if isinstance(value, str):
            patch[field] = value.strip()
    email = str(payload.get("email") or "").strip().lower()
    if email and email != str(user.get("email") or "").strip().lower():
        if not _server_helpers()._verify_password(
            str(payload.get("current_password") or ""), user.get("username") or "", user.get("password_hash") or ""):
            return jsonify({"error": "Current password is required to change the email."}), 403
    if email:
        if not _EMAIL_RE.match(email):
            return jsonify({"error": "Invalid email address."}), 400
        existing = gateway.auth_service.postgrest.request(
            "GET", "app_users",
            query={"email": f"eq.{email}", "select": "id", "limit": "1"},
        )
        if existing and existing[0].get("id") != user.get("id"):
            return jsonify({"error": "This email is already used by another account."}), 409
        patch["email"] = email
    new_password = str(payload.get("password") or "")
    current_password = str(payload.get("current_password") or "")
    rotated_epoch: Optional[float] = None
    if new_password:
        if len(new_password) < 8:
            return jsonify({"error": "Password must be at least 8 characters."}), 400
        if not _server_helpers()._verify_password(current_password, user.get("username") or "", user.get("password_hash") or ""):
            return jsonify({"error": "Current password is incorrect."}), 403
        rotated_epoch = time.time()
        patch["password_hash"] = _server_helpers()._hash_password_scrypt(new_password)
        patch["sessions_valid_after"] = rotated_epoch
    if not patch:
        return jsonify({"error": "Nothing to update."}), 400
    try:
        updated = gateway.auth_service.postgrest.request(
            "PATCH", "app_users", payload=patch, query={"id": f"eq.{user['id']}", "select": "*"},
            headers={"Prefer": "return=representation"},
        )
    except Exception as exc:
        if "23505" in str(exc) or "duplicate key" in str(exc).lower():
            return jsonify({"error": "This email is already used by another account."}), 409
        raise
    row = updated[0] if updated else user
    body: Dict[str, Any] = {"user": _safe(row)}
    if rotated_epoch is not None:
        body["managementToken"] = _server_helpers()._issue_management_session(
            user_id=str(row.get("id") or ""),
            username=str(row.get("username") or ""),
            email=row.get("email"),
            issued_at=rotated_epoch,
        )
    return jsonify(body), 200


def handle_users_by_ids(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    payload = request.get_json(silent=True) or {}
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > 200:
        return jsonify({"error": "ids must be a non-empty list (max 200)."}), 400
    clean: List[str] = []
    for raw_id in ids:
        parsed = _parse_uuid(raw_id)
        if not parsed:
            return jsonify({"error": "Invalid user id."}), 400
        clean.append(parsed)
    rows = gateway.auth_service.postgrest.request(
        "GET",
        "app_users",
        query={"id": f"in.({','.join(clean)})", "select": "id,username,name,avatar_url", "limit": "200"},
    )
    return jsonify({"users": rows or []}), 200


def handle_users_search(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    query_text = str(request.args.get("q") or "").strip()
    if len(query_text) < 1:
        return jsonify({"users": []}), 200
    like = _postgrest_ilike_pattern(query_text)
    if not like:
        return jsonify({"users": []}), 200
    rows = gateway.auth_service.postgrest.request(
        "GET",
        "app_users",
        query={
            "or": f"(username.ilike.{like},name.ilike.{like},email.ilike.{like})",
            "deleted_at": "is.null",
            "select": "id,username,name,email,avatar_url",
            "order": "username.asc",
            "limit": "20",
        },
    )
    return jsonify({"users": rows or []}), 200


def handle_admin_list_users(gateway) -> Tuple[Any, int]:
    forbidden = _server_helpers()._require_platform_admin()
    if forbidden:
        return forbidden
    rows = gateway.auth_service.postgrest.request(
        "GET", "app_users", query={"select": "*", "order": "created_at.desc", "limit": "500"}
    )
    return jsonify({"users": [_safe(row) for row in rows or []]}), 200


def handle_admin_create_user(gateway) -> Tuple[Any, int]:
    forbidden = _server_helpers()._require_platform_admin()
    if forbidden:
        return forbidden
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username") or "").strip().lower()
    password = str(payload.get("password") or "")
    if not username or len(password) < 8:
        return jsonify({"error": "Username and a password of at least 8 characters are required."}), 400
    raw_email = str(payload.get("email") or "").strip().lower() or None
    if raw_email and not _EMAIL_RE.match(raw_email):
        return jsonify({"error": "Invalid email address."}), 400
    email = raw_email
    postgrest = gateway.auth_service.postgrest
    if postgrest.request("GET", "app_users", query={"username": f"eq.{username}", "select": "id", "limit": "1"}):
        return jsonify({"error": "Username already exists."}), 409
    is_admin = bool(payload.get("is_admin")) or _server_helpers()._is_super_admin(username, email)
    created = postgrest.request(
        "POST",
        "app_users",
        payload={
            "username": username,
            "name": str(payload.get("name") or username).strip() or username,
            "email": email,
            "password_hash": _server_helpers()._hash_password_scrypt(password),
            "is_admin": is_admin,
        },
        query={"select": "id,username,name,email,is_admin"},
        headers={"Prefer": "return=representation"},
    )
    return jsonify({"user": _safe(created[0]) if created else {}}), 201


def handle_admin_update_user(gateway, user_id: str) -> Tuple[Any, int]:
    forbidden = _server_helpers()._require_platform_admin()
    if forbidden:
        return forbidden
    payload = request.get_json(silent=True) or {}
    patch: Dict[str, Any] = {}
    for field in ("name", "email", "avatar_url"):
        if isinstance(payload.get(field), str):
            patch[field] = payload[field].strip()
    if "is_admin" in payload:
        patch["is_admin"] = bool(payload.get("is_admin"))
    if "deleted_at" in payload:
        value = payload.get("deleted_at")
        patch["deleted_at"] = str(value).strip() if value else None
    if patch.get("deleted_at"):
        patch["sessions_valid_after"] = time.time()
    new_password = str(payload.get("password") or "")
    if new_password:
        if len(new_password) < 8:
            return jsonify({"error": "Password must be at least 8 characters."}), 400
        patch["password_hash"] = _server_helpers()._hash_password_scrypt(new_password)
        patch["sessions_valid_after"] = time.time()
    if not patch:
        return jsonify({"error": "Nothing to update."}), 400
    updated = gateway.auth_service.postgrest.request(
        "PATCH", "app_users", payload=patch, query={"id": f"eq.{user_id}", "select": "*"},
        headers={"Prefer": "return=representation"},
    )
    if not updated:
        return jsonify({"error": "User not found."}), 404
    if patch.get("deleted_at"):
        gateway.auth_service.postgrest.request(
            "PATCH",
            "api_tokens",
            payload={"is_active": False, "revoked_at": patch["deleted_at"]},
            query={"user_id": f"eq.{user_id}", "revoked_at": "is.null"},
            headers={"Prefer": "return=minimal"},
            expect_json=False,
        )
    return jsonify({"user": _safe(updated[0])}), 200


_TOKEN_FIELDS = "id,user_id,name,project_id,allow_submit,allow_delete,allow_cancel,is_active,revoked_at,expires_at,created_at,last_used_at"


def handle_list_tokens(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    rows = gateway.auth_service.postgrest.request(
        "GET", "api_tokens", query={"user_id": f"eq.{user['id']}", "select": _TOKEN_FIELDS, "order": "created_at.desc", "limit": "200"}
    )
    return jsonify({"tokens": rows or []}), 200


def handle_create_token(gateway) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip() or "api-token"
    raw_project_id = str(payload.get("project_id") or "").strip()
    if not raw_project_id:
        return jsonify({"error": "project_id is required."}), 400
    project_id = _parse_uuid(raw_project_id)
    if not project_id:
        return jsonify({"error": "Invalid project_id."}), 400
    postgrest = gateway.auth_service.postgrest
    projects = postgrest.request(
        "GET",
        "projects",
        query={"select": "id,user_id", "id": f"eq.{project_id}", "deleted_at": "is.null", "limit": "1"},
    )
    if not projects:
        return jsonify({"error": "Project not found."}), 404
    if not _user_can_manage_project_tokens(postgrest, user, projects[0]):
        return jsonify({"error": "Forbidden"}), 403

    expires_in_days_raw = payload.get("expires_in_days")
    expires_at_iso: Optional[str] = None
    if expires_in_days_raw is not None and str(expires_in_days_raw).strip() != "":
        try:
            expires_in_days = int(expires_in_days_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "expires_in_days must be an integer number of days."}), 400
        if expires_in_days <= 0 or expires_in_days > 3650:
            return jsonify({"error": "expires_in_days must be between 1 and 3650."}), 400
        expires_at_iso = (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).isoformat()

    token_plain = f"vbio_{secrets.token_urlsafe(32)}"
    token_hash = hashlib.sha256(token_plain.encode("utf-8")).hexdigest()
    created = gateway.auth_service.postgrest.request(
        "POST",
        "api_tokens",
        payload={
            "user_id": user["id"],
            "name": name[:80],
            "project_id": project_id,
            "token_hash": token_hash,
            "allow_submit": bool(payload.get("allow_submit", True)),
            "allow_delete": bool(payload.get("allow_delete", False)),
            "allow_cancel": bool(payload.get("allow_cancel", True)),
            "expires_at": expires_at_iso,
            "is_active": True,
        },
        query={"select": _TOKEN_FIELDS},
        headers={"Prefer": "return=representation"},
    )
    if not created:
        return jsonify({"error": "Failed to create the token."}), 500
    return jsonify({"token": created[0], "token_plain": token_plain}), 201


def handle_update_token(gateway, token_id: str) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    payload = request.get_json(silent=True) or {}
    patch: Dict[str, Any] = {}
    if "name" in payload:
        patch["name"] = str(payload.get("name") or "").strip()[:80]
    for flag in ("allow_submit", "allow_delete", "allow_cancel", "is_active"):
        if flag in payload:
            patch[flag] = bool(payload.get(flag))
    if "revoked_at" in payload:
        value = payload.get("revoked_at")
        patch["revoked_at"] = str(value).strip() if value else None
        patch["is_active"] = patch["revoked_at"] is None
    if not patch:
        return jsonify({"error": "Nothing to update."}), 400
    updated = gateway.auth_service.postgrest.request(
        "PATCH",
        "api_tokens",
        payload=patch,
        query={"id": f"eq.{token_id}", "user_id": f"eq.{user['id']}", "select": _TOKEN_FIELDS},
        headers={"Prefer": "return=representation"},
    )
    if not updated:
        return jsonify({"error": "Token not found."}), 404
    return jsonify({"token": updated[0]}), 200


def handle_delete_token(gateway, token_id: str) -> Tuple[Any, int]:
    user = _session_user(gateway.auth_service.postgrest)
    if not user:
        return _unauthorized()
    deleted = gateway.auth_service.postgrest.request(
        "DELETE", "api_tokens", query={"id": f"eq.{token_id}", "user_id": f"eq.{user['id']}", "select": "id"},
        headers={"Prefer": "return=representation"},
    )
    if not deleted:
        return jsonify({"error": "Token not found."}), 404
    return jsonify({"ok": True}), 200
