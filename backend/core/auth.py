import hmac


def token_is_valid(presented, expected):
    """Constant-time comparison of a presented credential with the configured one."""
    if not expected or presented is None:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
