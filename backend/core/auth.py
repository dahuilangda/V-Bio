import hashlib
import hmac
import re
from typing import Optional


SUBMITTER_HEADER = "X-VBio-Submitter"
_SUBMITTER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def token_is_valid(presented, expected):
    """Constant-time comparison of a presented credential with the configured one."""
    if not expected or presented is None:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))


def normalize_submitter(value) -> Optional[str]:
    """The canonical form of a submitter id; None when absent, ValueError when malformed."""
    value = str(value or "").strip()
    if not value:
        return None
    if not _SUBMITTER_ID.fullmatch(value):
        raise ValueError(f"Invalid {SUBMITTER_HEADER} header.")
    return value


def read_submitter(headers) -> Optional[str]:
    """The signed-in user the gateway names, or None for a caller that reached the runtime directly."""
    return normalize_submitter(headers.get(SUBMITTER_HEADER))


def request_owner(headers) -> str:
    """The scheduling owner of a request: the signed-in user, else a digest of the API token."""
    submitter = read_submitter(headers)
    if submitter:
        return f"user-{submitter}"
    token = str(headers.get("X-API-Token") or "")
    return hashlib.sha256(token.encode()).hexdigest()[:16] if token else "anonymous"
