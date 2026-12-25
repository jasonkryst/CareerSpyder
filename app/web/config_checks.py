"""Startup/configuration checks that must fail closed (audit 2026-09-27 H5, M5, M6)."""
import os
from urllib.parse import urlparse

# Values that are published in this repo (code default, .env.example) or
# obviously placeholders -- a session/reset-token key must never be one.
_INSECURE_SECRET_KEYS = frozenset({
    "", "dev-insecure-secret-change-me", "change-me-generate-a-real-secret", "change-me",
})
_MIN_SECRET_KEY_LENGTH = 32


def validate_secret_key(key: str) -> None:
    if key in _INSECURE_SECRET_KEYS or len(key) < _MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            "SECRET_KEY is missing, a published placeholder, or shorter than "
            f"{_MIN_SECRET_KEY_LENGTH} characters. Generate one with: "
            'python -c "import secrets; print(secrets.token_hex(32))"'
        )


def public_base_url() -> str | None:
    """The canonical external URL, or None. Security-sensitive links (password
    reset, invites) are built from this, never from the request's Host header."""
    value = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    return value or None


def session_cookie_secure(base_url: str | None) -> bool:
    # Only mark the cookie Secure when the site is actually served over HTTPS;
    # a plain-HTTP LAN deployment would otherwise be unable to log in.
    return bool(base_url and base_url.startswith("https://"))


def resolve_allowed_hosts(raw: str, base_url: str | None) -> list[str]:
    """Hostnames for TrustedHostMiddleware (#334).

    An explicit ALLOWED_HOSTS wins. Unset, it defaults to PUBLIC_BASE_URL's
    host plus localhost/127.0.0.1 (the container healthcheck) rather than
    every host, so a forged Host header can't reach the app when the
    operator has said what the site's address is. With neither set, any
    host is still accepted, as before."""
    explicit = [h.strip() for h in raw.split(",") if h.strip()]
    if explicit:
        return explicit
    host = urlparse(base_url).hostname if base_url else None
    if not host:
        return ["*"]
    return [host.lower(), "localhost", "127.0.0.1"]
