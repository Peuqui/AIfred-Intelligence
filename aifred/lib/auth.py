"""Central authentication primitives — single source of truth.

Two concerns live here so they cannot drift apart across call sites:

1. Service-token checks for the HTTP control endpoints (inject, webhook).
   Always constant-time, always fail-closed.
2. Integrity-protected username cookies for the web auto-login. The cookie
   is HMAC-signed with a server-side secret so a client cannot forge it to
   impersonate another account (the cookie sits behind the reverse proxy's
   own login, but the signature is the per-account boundary underneath it).

The server secret is read from AIFRED_SESSION_SECRET; if unset, a random
secret is generated once and persisted to ``data/.session_secret`` (0600).
Regenerating the secret invalidates existing cookies — users simply log in
again once; nothing breaks.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import time
from hashlib import sha256

from .config import AUTH_COOKIE_MAX_AGE_DAYS, DATA_DIR
from .credential_broker import broker
from .user_error import Refused, Unavailable

logger = logging.getLogger(__name__)

_SECRET_FILE = DATA_DIR / ".session_secret"
_secret_cache: bytes | None = None


# ============================================================
# SERVER SECRET
# ============================================================


def _session_secret() -> bytes:
    """Return the stable server secret used to sign cookies.

    Order: AIFRED_SESSION_SECRET env → persisted file → freshly generated +
    persisted. Cached after first read.
    """
    global _secret_cache
    if _secret_cache is not None:
        return _secret_cache

    env_value = broker.get("auth", "session_secret")
    if env_value:
        _secret_cache = env_value.encode()
        return _secret_cache

    if _SECRET_FILE.exists():
        _secret_cache = _SECRET_FILE.read_bytes().strip()
        if _secret_cache:
            return _secret_cache

    # Generate + persist a new secret (0600). Existing cookies become invalid.
    new_secret = secrets.token_hex(32).encode()
    _SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    _SECRET_FILE.write_bytes(new_secret)
    os.chmod(_SECRET_FILE, 0o600)
    logger.warning(
        "Generated new session secret at %s — existing login cookies are now "
        "invalid, users will be asked to log in once.", _SECRET_FILE
    )
    _secret_cache = new_secret
    return _secret_cache


# ============================================================
# SERVICE TOKEN (inject / webhook control endpoints)
# ============================================================


def require_service_token(service: str, provided: str | None) -> None:
    """Validate an API token for a control endpoint, constant-time, fail-closed.

    Raises ``Unavailable`` (503) if the token is not configured, ``Refused`` (403) if it is
    missing or wrong. ``service`` is the credential-broker service name
    (e.g. "inject", "webhook").
    """
    expected = broker.get(service, "api_token")
    if not expected:
        raise Unavailable("service_token_not_set", service=service, variable=f"{service.upper()}_API_TOKEN")
    if not provided or not hmac.compare_digest(provided, expected):
        raise Refused("invalid_token")


def require_bearer_token(service: str, authorization: str | None) -> None:
    """``require_service_token`` for the token of an ``Authorization: Bearer <token>`` header."""
    scheme, _, token = (authorization or "").partition(" ")
    require_service_token(service, token if scheme.lower() == "bearer" else None)


# ============================================================
# SIGNED USERNAME COOKIE (web auto-login)
# ============================================================

USERNAME_COOKIE_NAME = "aifred_username"


def sign_username(username: str) -> str:
    """Return ``username.<expires>.<hmac>`` — integrity-protected and expiring.

    The expiry timestamp (unix seconds) is part of the signed payload, so a
    client can neither forge the name nor extend the lifetime. Lifetime:
    AUTH_COOKIE_MAX_AGE_DAYS (config.py, env-overridable).
    """
    expires = int(time.time()) + AUTH_COOKIE_MAX_AGE_DAYS * 86400
    payload = f"{username}.{expires}"
    mac = hmac.new(_session_secret(), payload.encode(), sha256).hexdigest()
    return f"{payload}.{mac}"


def verify_signed_username(value: str) -> str | None:
    """Verify a signed username cookie. Return the username, or None if
    invalid, malformed or expired.

    Returns None (caller falls back to the login dialog) on any mismatch — no
    exception, because a malformed/forged/expired cookie is an expected,
    non-fatal case. Cookies in the pre-expiry format (``username.<mac>``)
    verify as invalid — those users simply log in once.
    """
    if not value or value.count(".") < 2:
        return None
    payload, _, mac = value.rpartition(".")
    username, _, expires_str = payload.rpartition(".")
    if not username or not mac or not expires_str.isdigit():
        return None
    expected = hmac.new(_session_secret(), payload.encode(), sha256).hexdigest()
    if not hmac.compare_digest(mac, expected):
        return None
    if time.time() >= int(expires_str):
        return None
    return username


# ============================================================
# SCOPED TOKEN (what a page may load next to itself, /_page/)
# ============================================================


def sign_scoped(purpose: str, payload: str) -> str:
    """Return ``payload.<expires>.<hmac>``, expiring like the login cookie (AUTH_COOKIE_MAX_AGE_DAYS).

    ``purpose`` is part of the MAC only: a token made for one purpose never verifies for another, and never as a
    login cookie (whose MAC covers no purpose). ``payload`` must not contain a dot.
    """
    expires = int(time.time()) + AUTH_COOKIE_MAX_AGE_DAYS * 86400
    text = f"{purpose}:{payload}.{expires}"
    return f"{payload}.{expires}.{hmac.new(_session_secret(), text.encode(), sha256).hexdigest()}"


def verify_scoped(purpose: str, value: str) -> str | None:
    """The payload of a ``sign_scoped`` token, None when it is malformed, forged, expired or of another purpose."""
    parts = value.split(".")
    if len(parts) != 3 or not parts[0] or not parts[1].isdigit():
        return None
    payload, expires, mac = parts
    expected = hmac.new(_session_secret(), f"{purpose}:{payload}.{expires}".encode(), sha256).hexdigest()
    if not hmac.compare_digest(mac, expected) or time.time() >= int(expires):
        return None
    return payload
