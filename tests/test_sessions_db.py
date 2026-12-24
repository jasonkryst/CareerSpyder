"""Server-side session records (#326)."""
from datetime import UTC, datetime, timedelta

from app import db

WEEK = 7 * 24 * 3600


def _user(conn, name="sess"):
    return db.create_user(conn, name, f"{name}@test.local", "x")["id"]


def test_create_session_returns_an_unguessable_id(pg_conn):
    uid = _user(pg_conn)
    a, b = db.create_session(pg_conn, uid), db.create_session(pg_conn, uid)
    assert a != b
    assert len(a) >= 32


def test_a_fresh_session_is_valid(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    assert db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_an_unknown_session_id_is_invalid(pg_conn):
    uid = _user(pg_conn)
    assert not db.session_is_valid(pg_conn, uid, "not-a-real-session", max_age_s=WEEK, idle_s=0)


def test_deleted_session_is_invalid(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    db.delete_session(pg_conn, uid, sid)
    assert not db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_session_older_than_max_age_is_invalid(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    pg_conn.execute("UPDATE user_sessions SET created_at = NOW() - INTERVAL '8 days' WHERE id = %s", (sid,))
    assert not db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_idle_timeout_applies_only_when_enabled(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    pg_conn.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '2 hours' WHERE id = %s", (sid,))
    # Checked first: a successful validation refreshes last_seen_at.
    assert not db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=3600)
    assert db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_validating_refreshes_a_stale_last_seen(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    pg_conn.execute("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE id = %s", (sid,))
    db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)
    seen = pg_conn.execute("SELECT last_seen_at FROM user_sessions WHERE id = %s", (sid,)).fetchone()[0]
    assert datetime.now(UTC) - seen < timedelta(minutes=1)


def test_delete_user_sessions_can_keep_the_current_one(pg_conn):
    uid = _user(pg_conn)
    keep, other1, other2 = (db.create_session(pg_conn, uid) for _ in range(3))
    assert db.delete_user_sessions(pg_conn, uid, except_session_id=keep) == 2
    assert db.session_is_valid(pg_conn, uid, keep, max_age_s=WEEK, idle_s=0)
    for other in (other1, other2):
        assert not db.session_is_valid(pg_conn, uid, other, max_age_s=WEEK, idle_s=0)
    assert db.count_user_sessions(pg_conn, uid) == 1


def test_password_change_revokes_every_session(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    db.update_password(pg_conn, uid, "new-hash")
    assert not db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_deactivation_revokes_every_session(pg_conn):
    uid = _user(pg_conn)
    sid = db.create_session(pg_conn, uid)
    db.deactivate_user(pg_conn, uid)
    assert db.count_user_sessions(pg_conn, uid) == 0
    assert not db.session_is_valid(pg_conn, uid, sid, max_age_s=WEEK, idle_s=0)


def test_creating_a_session_prunes_that_users_expired_rows(pg_conn):
    uid = _user(pg_conn)
    old = db.create_session(pg_conn, uid)
    pg_conn.execute("UPDATE user_sessions SET created_at = NOW() - INTERVAL '31 days' WHERE id = %s", (old,))
    db.create_session(pg_conn, uid)
    assert pg_conn.execute("SELECT COUNT(*) FROM user_sessions WHERE id = %s", (old,)).fetchone()[0] == 0


def test_sessions_are_removed_with_the_user(pg_conn):
    uid = _user(pg_conn)
    db.create_session(pg_conn, uid)
    pg_conn.execute("DELETE FROM users WHERE id = %s", (uid,))
    assert pg_conn.execute("SELECT COUNT(*) FROM user_sessions WHERE user_id = %s", (uid,)).fetchone()[0] == 0
