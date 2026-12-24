"""Digest recipient verification (#335): DB layer, rules, tokens, scheduler."""
from unittest.mock import patch

import pytest

from app import db, digest_recipients, scheduler
from app.digest import Digest
from app.web.auth import hash_password

SECRET = "test-secret-key-0123456789abcdef-0123456789abcdef"


def _member(conn, name="mem"):
    return db.create_user(conn, name, f"{name}@test.local", "x")


def _admin(conn, name="adm"):
    return db.create_user(conn, name, f"{name}@test.local", "x", role="admin")


# --- DB layer ---------------------------------------------------------------

def test_new_addresses_are_unverified(pg_conn):
    u = _member(pg_conn)
    assert db.get_verified_recipients(pg_conn, u["id"]) == set()


def test_marking_verified_is_case_insensitive_and_idempotent(pg_conn):
    u = _member(pg_conn)
    db.mark_recipient_verified(pg_conn, u["id"], "Friend@Example.com")
    db.mark_recipient_verified(pg_conn, u["id"], "friend@example.com")
    assert db.get_verified_recipients(pg_conn, u["id"]) == {"friend@example.com"}


def test_claiming_a_confirmation_is_limited_to_once_a_day(pg_conn):
    u = _member(pg_conn)
    assert db.claim_recipient_confirmation(pg_conn, u["id"], "f@example.com") is True
    assert db.claim_recipient_confirmation(pg_conn, u["id"], "F@example.com") is False
    pg_conn.execute("UPDATE digest_recipients SET last_sent_at = NOW() - INTERVAL '25 hours'")
    assert db.claim_recipient_confirmation(pg_conn, u["id"], "f@example.com") is True


def test_a_verified_address_is_never_claimed_again(pg_conn):
    u = _member(pg_conn)
    db.mark_recipient_verified(pg_conn, u["id"], "f@example.com")
    pg_conn.execute("UPDATE digest_recipients SET last_sent_at = NOW() - INTERVAL '25 hours'")
    assert db.claim_recipient_confirmation(pg_conn, u["id"], "f@example.com") is False


# --- deliverability rules ---------------------------------------------------

def test_a_member_always_reaches_their_own_account_email(pg_conn):
    u = _member(pg_conn)
    assert digest_recipients.deliverable(pg_conn, u, ["MEM@test.local"]) == ["MEM@test.local"]


def test_a_member_cannot_reach_an_unverified_address(pg_conn):
    u = _member(pg_conn)
    assert digest_recipients.deliverable(pg_conn, u, ["stranger@example.com", "mem@test.local"]) == [
        "mem@test.local",
    ]


def test_a_member_reaches_a_verified_address(pg_conn):
    u = _member(pg_conn)
    db.mark_recipient_verified(pg_conn, u["id"], "friend@example.com")
    assert digest_recipients.deliverable(pg_conn, u, ["Friend@example.com"]) == ["Friend@example.com"]


def test_admins_are_exempt(pg_conn):
    a = _admin(pg_conn)
    assert digest_recipients.deliverable(pg_conn, a, ["anyone@example.com"]) == ["anyone@example.com"]


def test_needing_confirmation_lists_only_unverified_foreign_addresses(pg_conn):
    u = _member(pg_conn)
    db.mark_recipient_verified(pg_conn, u["id"], "ok@example.com")
    assert digest_recipients.needing_confirmation(
        pg_conn, u, ["mem@test.local", "ok@example.com", "new@example.com"],
    ) == ["new@example.com"]


def test_admins_never_need_confirmation(pg_conn):
    a = _admin(pg_conn)
    assert digest_recipients.needing_confirmation(pg_conn, a, ["new@example.com"]) == []


# --- tokens -----------------------------------------------------------------

def test_token_round_trips_user_and_address():
    token = digest_recipients.make_token(SECRET, "user-1", "Friend@Example.com")
    assert digest_recipients.read_token(SECRET, token) == ("user-1", "friend@example.com")


@pytest.mark.parametrize("tamper", [
    lambda t: t[:-2] + ("A" if t[-2] != "A" else "B") + t[-1],
    lambda t: "garbage",
    lambda t: "",
])
def test_tampered_tokens_are_rejected(tamper):
    token = digest_recipients.make_token(SECRET, "user-1", "f@example.com")
    assert digest_recipients.read_token(SECRET, tamper(token)) is None


def test_token_from_another_secret_is_rejected():
    token = digest_recipients.make_token("another-secret-key-0123456789abcdef0123", "u", "f@example.com")
    assert digest_recipients.read_token(SECRET, token) is None


def test_expired_tokens_are_rejected():
    token = digest_recipients.make_token(SECRET, "u", "f@example.com")
    assert digest_recipients.read_token(SECRET, token, max_age=-1) is None


def test_reset_tokens_are_not_accepted_as_recipient_tokens(pg_conn):
    from app.web.auth import generate_reset_token
    reset = generate_reset_token(SECRET, "u", "f@example.com", "hash")
    assert digest_recipients.read_token(SECRET, reset) is None


def test_confirmation_email_escapes_the_username():
    html = digest_recipients.confirmation_email_html("<b>eve</b>", "https://jobs.example.com/x?t=1&u=2")
    assert "<b>eve</b>" not in html
    assert "&lt;b&gt;eve&lt;/b&gt;" in html
    assert 'href="https://jobs.example.com/x?t=1&amp;u=2"' in html


# --- scheduler integration --------------------------------------------------

def _run_digest_for(pg_dsn, monkeypatch, make_user, email_to, verified=()):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            # Digest SMTP comes from an admin's settings.
            smtp_admin = db.create_user(conn, "smtpadm", "smtpadm@test.local", "x", role="admin")
            db.save_settings(conn, smtp_admin["id"], "smtp.example.com", 587, "user", "from@x.test")
            user = make_user(conn)
            db.save_settings(conn, user["id"], "smtp.example.com", 587, "user", "from@x.test")
            db.save_preferences(conn, user["id"], "mon,tue,wed,thu,fri,sat,sun", False, email_to)
            for addr in verified:
                db.mark_recipient_verified(conn, user["id"], addr)
        summary = type("S", (), {"new_jobs": [], "failed_sources": ["Bad Co"], "run_id": 1})()
        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user["id"]: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("S", "<p>B</p>")), \
             patch("app.scheduler.emailer.send_email") as send:
            scheduler.run_and_notify(pool)
        return send
    finally:
        pool.close()


def _member_with_password(conn):
    return db.create_user(conn, "dmem", "dmem@test.local", hash_password("pw"))


def test_member_digest_skips_unverified_recipients(pg_dsn, monkeypatch):
    send = _run_digest_for(pg_dsn, monkeypatch, _member_with_password, "dmem@test.local,stranger@example.com")
    send.assert_called_once()
    assert send.call_args.args[5] == ["dmem@test.local"]


def test_member_digest_includes_verified_recipients(pg_dsn, monkeypatch):
    send = _run_digest_for(pg_dsn, monkeypatch, _member_with_password,
                           "friend@example.com", verified=["friend@example.com"])
    assert send.call_args.args[5] == ["friend@example.com"]


def test_member_digest_with_only_unverified_recipients_is_not_sent(pg_dsn, monkeypatch):
    send = _run_digest_for(pg_dsn, monkeypatch, _member_with_password, "stranger@example.com")
    send.assert_not_called()


def test_admin_digest_reaches_every_recipient(pg_dsn, monkeypatch):
    send = _run_digest_for(
        pg_dsn, monkeypatch,
        lambda c: db.create_user(c, "dadm", "dadm@test.local", hash_password("pw"), role="admin"),
        "anyone@example.com",
    )
    assert send.call_args.args[5] == ["anyone@example.com"]
