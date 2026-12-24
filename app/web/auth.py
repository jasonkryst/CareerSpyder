"""Session helpers, FastAPI dependencies, and password utilities for auth."""
import hashlib
import logging
import os

import bcrypt as _bcrypt
import psycopg
from fastapi import Depends, HTTPException, Request
from itsdangerous import BadData, URLSafeTimedSerializer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
from starlette.types import ASGIApp

from app import db
from app.security.password_policy import MAX_PASSWORD_BYTES

logger = logging.getLogger(__name__)


# bcrypt only hashes the first 72 bytes and bcrypt>=5 raises beyond that;
# MAX_PASSWORD_BYTES (72) lives in password_policy as the single source.


def password_too_long(plaintext: str) -> bool:
    return len(plaintext.encode()) > MAX_PASSWORD_BYTES


def hash_password(plaintext: str) -> str:
    return _bcrypt.hashpw(plaintext.encode(), _bcrypt.gensalt()).decode()


def verify_password(plaintext: str, hashed: str) -> bool:
    if password_too_long(plaintext):
        return False
    return _bcrypt.checkpw(plaintext.encode(), hashed.encode())


def password_fingerprint(pw_hash: str) -> str:
    """Short digest of the stored hash. Kept in the session so any password
    change or reset invalidates every other session (audit M5)."""
    return hashlib.sha256(pw_hash.encode()).hexdigest()[:16]


# Matches SessionMiddleware's cookie max_age in main.py; enforced server-side
# too, so a cookie can't outlive it by being re-signed (#326).
SESSION_MAX_AGE_S = 7 * 24 * 3600


def session_idle_seconds() -> int:
    """SESSION_IDLE_HOURS (default 0 = off): sign out a session unused for
    that long. Read per call so it can change without a restart in tests."""
    try:
        hours = float(os.environ.get("SESSION_IDLE_HOURS", "0") or 0)
    except ValueError:
        return 0
    return max(0, int(hours * 3600))


def start_session(request: Request, user_with_hash: dict) -> None:
    """Begin a fresh session: anything already in the cookie is discarded and
    a new server-side session id is issued (#326)."""
    with request.app.state.pool.connection() as conn:
        session_id = db.create_session(conn, user_with_hash["id"])
    request.session.clear()
    request.session["user_id"] = user_with_hash["id"]
    request.session["pw_fp"] = password_fingerprint(user_with_hash["password_hash"])
    request.session["sid"] = session_id


def end_session(request: Request) -> None:
    """Revoke this browser's session server-side and clear its cookie (#326)."""
    user_id, session_id = request.session.get("user_id"), request.session.get("sid")
    if user_id and session_id:
        with request.app.state.pool.connection() as conn:
            db.delete_session(conn, user_id, session_id)
    request.session.clear()


def load_session_user(request: Request) -> dict | None:
    """The session's user (without password_hash), or None -- clearing the
    session if the user is gone, deactivated, or changed password since."""
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    session_id = request.session.get("sid")
    with request.app.state.pool.connection() as conn:
        user = db.get_user_by_id_with_hash(conn, user_id)
        session_ok = isinstance(session_id, str) and bool(session_id) and user is not None and db.session_is_valid(
            conn, user_id, session_id,
            max_age_s=SESSION_MAX_AGE_S, idle_s=session_idle_seconds(),
        )
    if (
        user is None or not user["is_active"] or not session_ok
        or request.session.get("pw_fp") != password_fingerprint(user["password_hash"])
    ):
        request.session.clear()
        return None
    return {k: v for k, v in user.items() if k != "password_hash"}


def get_current_user(request: Request) -> dict | None:
    """Returns the session user dict, or None if the session has no valid user."""
    return load_session_user(request)


def require_user(user: dict | None = Depends(get_current_user)) -> dict:
    """FastAPI dependency: raises 401 if not authenticated."""
    if user is None:
        raise HTTPException(status_code=401)
    return user


def require_admin(user: dict = Depends(require_user)) -> dict:
    """FastAPI dependency: raises 403 if the user is not an admin."""
    if user["role"] != "admin":
        raise HTTPException(status_code=403)
    return user


class UserContextMiddleware(BaseHTTPMiddleware):
    """Sets request.state.user from the session on every non-static request.

    This makes the current user available in Jinja2 templates via
    `request.state.user` without passing it to every TemplateResponse.
    Must be registered after SessionMiddleware so the session is already
    populated when this middleware runs.
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next) -> Response:
        if not request.url.path.startswith("/static"):
            try:
                request.state.user = load_session_user(request)
            except Exception:
                logger.exception("UserContextMiddleware: failed to load session user")
                request.state.user = None
        return await call_next(request)


_RESET_SALT = "password-reset"


def generate_reset_token(secret_key: str, user_id: str, email: str, pw_hash: str) -> str:
    s = URLSafeTimedSerializer(secret_key)
    pw_fp = hashlib.sha256(pw_hash.encode()).hexdigest()[:8]
    return s.dumps({"user_id": user_id, "email": email, "pw_fp": pw_fp}, salt=_RESET_SALT)


def verify_reset_token(
    secret_key: str, token: str, conn: psycopg.Connection, max_age: int = 3600,
) -> dict | None:
    s = URLSafeTimedSerializer(secret_key)
    try:
        payload = s.loads(token, salt=_RESET_SALT, max_age=max_age)
    except BadData:
        return None
    user = db.get_user_by_id_with_hash(conn, payload["user_id"])
    if user is None or not user["is_active"]:
        return None
    expected_fp = hashlib.sha256(user["password_hash"].encode()).hexdigest()[:8]
    if payload.get("pw_fp") != expected_fp:
        return None
    return user
