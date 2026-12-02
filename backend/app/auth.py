"""A4 — auth. Reads are open to everyone; writes/triggers require sign-in. Gating is config-driven
(AUTH_ENABLED, default off) so local dev and the test harness are unchanged until a deployment
turns it on. Three ways a write is allowed when auth is on:
  1. a valid signed session cookie (set by the GitHub OAuth callback),
  2. a loopback request (the co-located self-hosted runner's unauthenticated POST /api/runs),
  3. a matching X-Service-Token header (an explicit service credential).

Session cookies are signed with stdlib hmac — no new dependency, no session framework.
"""
from __future__ import annotations

import hashlib
import hmac

from fastapi import HTTPException, Request

from . import config

COOKIE = "eval_session"
# Real loopback hosts the co-located runner uses. Starlette's TestClient reports host "testclient";
# we only treat that as loopback when AUTH_TEST_LOOPBACK is set (the test harness), never in prod —
# so a production deployment can't be fooled by a client literally named "testclient".
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


_DEFAULT_SECRET = "dev-insecure-secret"


def _secret() -> str:
    return config.get("SESSION_SECRET") or _DEFAULT_SECRET


def check_config() -> None:
    """Called at startup. Refuse to run with auth enabled but the signing secret still the public
    default — otherwise anyone could forge a session cookie for any username. Fail fast and loud."""
    if auth_enabled() and _secret() == _DEFAULT_SECRET:
        raise RuntimeError(
            "AUTH_ENABLED is set but SESSION_SECRET is unset (using the public default). "
            "Set a strong SESSION_SECRET before enabling auth — refusing to start.")


def sign(username: str) -> str:
    sig = hmac.new(_secret().encode(), username.encode(), hashlib.sha256).hexdigest()
    return f"{username}.{sig}"


def verify(cookie: str | None) -> str | None:
    """Return the username if the cookie's signature is valid, else None."""
    if not cookie or "." not in cookie:
        return None
    username, _, sig = cookie.rpartition(".")
    if hmac.compare_digest(sign(username), f"{username}.{sig}"):
        return username
    return None


def auth_enabled() -> bool:
    v = (config.get("AUTH_ENABLED") or "").strip().lower()
    return v in ("1", "true", "yes", "on")


def current_user(request: Request) -> str | None:
    return verify(request.cookies.get(COOKIE))


def require_user(request: Request) -> str:
    """FastAPI dependency for write/trigger routes. Returns an identity string; raises 401 when
    auth is on and the caller is neither signed in, nor loopback, nor holding the service token."""
    if not auth_enabled():
        return "anonymous (auth disabled)"
    user = current_user(request)
    if user:
        return user
    client_host = request.client.host if request.client else None
    loopback = set(_LOOPBACK)
    if config.get("AUTH_TEST_LOOPBACK"):
        loopback.add("testclient")   # test harness only; never set in production
    if client_host in loopback:
        return "loopback"
    token = request.headers.get("X-Service-Token")
    if token and config.get("SERVICE_TOKEN") and hmac.compare_digest(token, config.get("SERVICE_TOKEN")):
        return "service-token"
    raise HTTPException(401, "sign in required for this action")
