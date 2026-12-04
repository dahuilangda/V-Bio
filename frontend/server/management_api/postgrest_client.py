from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional

import requests


def _sign_jwt_hs256(secret: str, claims: Dict[str, Any]) -> str:
    header = {"alg": "HS256", "typ": "JWT"}

    def b64(obj: Dict[str, Any]) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    signing_input = f"{b64(header)}.{b64(claims)}"
    signature = hmac.new(secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256).digest()
    return f"{signing_input}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"


class PostgrestClient:
    """PostgREST client. Every request carries a short-lived signed JWT: `service_role`
    for the management API itself, `authenticated` with the caller's user id when a
    signed-in user's data request is forwarded, which is what row-level security keys on."""

    JWT_LIFETIME_SECONDS = 60

    def __init__(
        self,
        *,
        base_url: str,
        jwt_secret: str,
        timeout_seconds: float,
        session: requests.Session,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._jwt_secret = jwt_secret.strip()
        if not self._jwt_secret:
            raise RuntimeError("PGRST_JWT_SECRET is required: the management API signs its database requests with it")
        self.timeout_seconds = float(timeout_seconds)
        self.session = session

    def headers(self, extra: Optional[Dict[str, str]] = None, *, user_id: Optional[str] = None) -> Dict[str, str]:
        identity = {"role": "authenticated", "user_id": user_id} if user_id else {"role": "service_role"}
        now = int(time.time())
        claims = {"iat": now, "exp": now + self.JWT_LIFETIME_SECONDS, **identity}
        signed = _sign_jwt_hs256(self._jwt_secret, claims)
        return {"Content-Type": "application/json", "Authorization": f"Bearer {signed}", **(extra or {})}

    def request(
        self,
        method: str,
        table_or_view: str,
        *,
        query: Optional[Dict[str, str]] = None,
        payload: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
        expect_json: bool = True,
    ) -> Any:
        url = f"{self.base_url}/{table_or_view.lstrip('/')}"
        response = self.session.request(
            method,
            url,
            params=query,
            json=payload,
            headers=self.headers(headers),
            timeout=self.timeout_seconds,
        )
        if not response.ok:
            text = response.text.strip()
            raise RuntimeError(f"PostgREST {response.status_code}: {text}")
        if not expect_json or response.status_code == 204:
            return None
        if not response.content:
            return None
        return response.json()

    def forward(
        self,
        method: str,
        relation: str,
        *,
        user_id: str,
        timeout_seconds: float,
        query: str = "",
        headers: Optional[Dict[str, str]] = None,
        body: Optional[bytes] = None,
    ) -> requests.Response:
        """Sends one data request of a signed-in user through as it came in. The query
        string is passed on unchanged: it is PostgREST syntax already."""
        url = f"{self.base_url}/{relation}" + (f"?{query}" if query else "")
        return self.session.request(
            method,
            url,
            data=body,
            headers=self.headers(headers, user_id=user_id),
            timeout=timeout_seconds,
        )
