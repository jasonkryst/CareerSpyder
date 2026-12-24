"""Who a digest may be sent to (#335).

Any member can list up to MAX_DIGEST_RECIPIENTS addresses, and a member's
own sources steer the digest's content, so an unchecked list would let the
instance mail third parties as the admin's SMTP identity. The rule:

* an admin's digest reaches every listed address (admins own the SMTP
  account anyway);
* a member's digest reaches their own account email, plus any address that
  confirmed through a signed link sent to it.

Confirmation emails go out at most once a day per address and at most
MAX_CONFIRMATIONS_PER_DAY per user, so the confirmation itself can't become
the spam channel.
"""
import logging
import os
from html import escape

import psycopg
from itsdangerous import BadData, URLSafeTimedSerializer

from app import db, emailer

logger = logging.getLogger(__name__)

_SALT = "digest-recipient"
TOKEN_MAX_AGE_S = 7 * 24 * 3600
MAX_CONFIRMATIONS_PER_DAY = 10


def _norm(addr: str) -> str:
    return db.normalize_email(addr)


def deliverable(conn: psycopg.Connection, user: dict, addresses: list[str]) -> list[str]:
    """The subset of `addresses` this user's digest may be sent to."""
    if user.get("role") == "admin":
        return list(addresses)
    own = _norm(user.get("email") or "")
    verified = db.get_verified_recipients(conn, user["id"])
    return [a for a in addresses if _norm(a) == own or _norm(a) in verified]


def needing_confirmation(conn: psycopg.Connection, user: dict, addresses: list[str]) -> list[str]:
    """Addresses in the list that this user can't send to until they confirm."""
    allowed = {_norm(a) for a in deliverable(conn, user, addresses)}
    seen: set[str] = set()
    pending = []
    for addr in addresses:
        key = _norm(addr)
        if key not in allowed and key not in seen:
            seen.add(key)
            pending.append(key)
    return pending


def make_token(secret_key: str, user_id: str, email: str) -> str:
    return URLSafeTimedSerializer(secret_key).dumps(
        {"user_id": user_id, "email": _norm(email)}, salt=_SALT,
    )


def read_token(secret_key: str, token: str, max_age: int = TOKEN_MAX_AGE_S) -> tuple[str, str] | None:
    """(user_id, email) from a valid, unexpired token, else None."""
    if not token:
        return None
    try:
        payload = URLSafeTimedSerializer(secret_key).loads(token, salt=_SALT, max_age=max_age)
    except BadData:
        return None
    if not isinstance(payload, dict):
        return None
    user_id, email = payload.get("user_id"), payload.get("email")
    if not isinstance(user_id, str) or not isinstance(email, str):
        return None
    return user_id, email


def confirmation_email_html(username: str, confirm_url: str) -> str:
    u, link = escape(username), escape(confirm_url, quote=True)
    return (
        f"<p>The CareerSpyder user <strong>{u}</strong> asked to send their job digest "
        f"emails to this address.</p>"
        f'<p>If you expected this, <a href="{link}">confirm this address</a>. '
        f"The link expires in 7 days.</p>"
        f"<p>If you didn't, ignore this email: nothing will be sent to you.</p>"
    )


def send_confirmations(smtp: dict, items: list[tuple[str, str]], username: str) -> None:
    """Background task: email each (address, confirm_url). Failures are logged
    per address so one bad address doesn't stop the rest."""
    for addr, url in items:
        try:
            emailer.send_email(
                smtp_host=smtp["smtp_host"], smtp_port=smtp["smtp_port"], smtp_user=smtp["smtp_user"],
                smtp_password=os.environ.get("SMTP_PASSWORD", ""), email_from=smtp["email_from"],
                email_to=[addr], subject="Confirm CareerSpyder digest emails",
                html_body=confirmation_email_html(username, url),
            )
        except Exception:
            logger.exception("Failed to send a digest-recipient confirmation")
