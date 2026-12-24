import pytest

from app import checker, db, orchestrator
from app.models import Job

KEY = "greenhouse:1"


def _job(key: str = KEY, source_id: str = "src") -> Job:
    return Job(key=key, title="Engineer", url=f"https://boards.example/{key}",
               source_name="Acme", source_id=source_id)


@pytest.fixture
def two_users(pg_conn):
    alice = db.create_user(pg_conn, "alice", "alice@test.local", "x")
    bob = db.create_user(pg_conn, "bob", "bob@test.local", "x")
    return alice["id"], bob["id"]


def _save(conn, user_id: str, job: Job | None = None) -> None:
    db.save_jobs(conn, [job or _job()], db.start_run(conn, user_id=user_id), user_id=user_id)


def test_same_job_key_is_saved_once_per_user(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    assert db.get_new_jobs(pg_conn, bob, [_job()]) == [_job()]
    _save(pg_conn, bob)
    count = pg_conn.execute("SELECT COUNT(*) FROM jobs WHERE key = %s", (KEY,)).fetchone()[0]
    assert count == 2


def test_reconcile_for_one_user_leaves_other_users_jobs_active(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, bob, _job(source_id="src-bob"))
    db.reconcile_jobs(pg_conn, alice, set(), set(), [])
    removed_at = pg_conn.execute("SELECT removed_at FROM jobs WHERE user_id = %s", (bob,)).fetchone()[0]
    assert removed_at is None


def test_run_once_for_one_user_leaves_other_users_jobs_active(pg_conn, two_users, monkeypatch):
    alice, bob = two_users
    monkeypatch.setattr(orchestrator, "geocode_pending", lambda *args, **kwargs: None)
    _save(pg_conn, bob, _job(source_id="src-bob"))
    orchestrator.run_once(pg_conn, [], user_id=alice)
    removed_at = pg_conn.execute("SELECT removed_at FROM jobs WHERE user_id = %s", (bob,)).fetchone()[0]
    assert removed_at is None


@pytest.mark.parametrize("mutate", [
    lambda conn, uid: db.mark_job_removed(conn, uid, KEY),
    lambda conn, uid: db.set_job_status(conn, uid, KEY, "applied"),
    lambda conn, uid: db.set_job_duplicate(conn, uid, KEY),
    lambda conn, uid: db.clear_job_duplicate(conn, uid, KEY),
    lambda conn, uid: db.clear_location_override(conn, uid, KEY),
    lambda conn, uid: db.set_job_notes(conn, uid, KEY, "x"),
], ids=["remove", "status", "dup", "undup", "clear-override", "notes"])
def test_job_mutations_by_a_non_owner_raise_keyerror(pg_conn, two_users, mutate):
    alice, bob = two_users
    _save(pg_conn, alice)
    with pytest.raises(KeyError):
        mutate(pg_conn, bob)
    row = pg_conn.execute(
        "SELECT status, removed_at, is_duplicate FROM jobs WHERE user_id = %s AND key = %s", (alice, KEY),
    ).fetchone()
    assert row == (None, None, False)


def test_set_job_notes_by_a_non_owner_raises_and_leaves_notes_unset(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    with pytest.raises(KeyError):
        db.set_job_notes(pg_conn, bob, KEY, "x")
    notes = pg_conn.execute(
        "SELECT notes FROM jobs WHERE user_id = %s AND key = %s", (alice, KEY),
    ).fetchone()[0]
    assert notes is None


def test_bulk_set_status_by_a_non_owner_updates_nothing(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    count = db.bulk_set_status(pg_conn, bob, [KEY], "applied")
    assert count == 0
    row = pg_conn.execute(
        "SELECT status FROM jobs WHERE user_id = %s AND key = %s", (alice, KEY),
    ).fetchone()
    assert row == (None,)


def test_bulk_set_status_with_mixed_ownership_only_updates_owned_keys(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice, _job(key="shared", source_id="a"))
    _save(pg_conn, bob, _job(key="shared", source_id="b"))
    count = db.bulk_set_status(pg_conn, alice, ["shared"], "applied")
    assert count == 1
    alice_status = pg_conn.execute(
        "SELECT status FROM jobs WHERE user_id = %s AND key = 'shared'", (alice,),
    ).fetchone()[0]
    bob_status = pg_conn.execute(
        "SELECT status FROM jobs WHERE user_id = %s AND key = 'shared'", (bob,),
    ).fetchone()[0]
    assert alice_status == "applied"
    assert bob_status is None


def test_bulk_set_enabled_by_a_non_owner_updates_nothing(pg_conn, two_users):
    from app.config import GreenhouseSource
    alice, bob = two_users
    db.add_source(pg_conn, alice, GreenhouseSource(id="s1", name="S1", type="greenhouse", board_token="t1"))
    count = db.bulk_set_enabled(pg_conn, bob, ["s1"], False)
    assert count == 0
    assert db.list_sources(pg_conn, alice)[0].enabled is True


def test_bulk_set_enabled_with_mixed_ownership_only_updates_owned_ids(pg_conn, two_users):
    from app.config import GreenhouseSource
    alice, bob = two_users
    db.add_source(pg_conn, alice, GreenhouseSource(id="shared", name="S1", type="greenhouse", board_token="t1"))
    db.add_source(pg_conn, bob, GreenhouseSource(id="shared2", name="S2", type="greenhouse", board_token="t2"))
    count = db.bulk_set_enabled(pg_conn, alice, ["shared", "shared2"], False)
    assert count == 1
    assert db.list_sources(pg_conn, alice)[0].enabled is False
    assert db.list_sources(pg_conn, bob)[0].enabled is True


def test_clear_jobs_only_deletes_the_callers_jobs(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    _save(pg_conn, bob)
    db.clear_jobs(pg_conn, bob)
    owners = [r[0] for r in pg_conn.execute("SELECT user_id::text FROM jobs").fetchall()]
    assert owners == [alice]


def test_clear_jobs_also_deletes_only_the_callers_job_status_history(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    _save(pg_conn, bob)
    db.set_job_status(pg_conn, alice, KEY, "applied")
    db.set_job_status(pg_conn, bob, KEY, "rejected")

    db.clear_jobs(pg_conn, bob)

    owners = [
        r[0] for r in pg_conn.execute("SELECT user_id::text FROM job_status_history").fetchall()
    ]
    assert owners == [alice]


def test_mark_emailed_only_touches_the_callers_copy_of_a_shared_key(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    _save(pg_conn, bob)
    db.mark_emailed(pg_conn, alice, [KEY])
    bob_emailed = pg_conn.execute(
        "SELECT emailed_at FROM jobs WHERE user_id = %s AND key = %s", (bob, KEY),
    ).fetchone()[0]
    assert bob_emailed is None


def test_check_job_urls_with_no_user_id_checks_each_owners_own_url(pg_conn, two_users):
    """None means "check every user's jobs" (the admin's manual Check job
    URLs) -- it must still check each owner's own copy of a shared key
    against that owner's own URL, not cross-contaminate results."""
    alice, bob = two_users
    key = "lever:dead"
    _save(pg_conn, alice, Job(key=key, title="E", url="https://alice.example/dead",
                               source_name="S", source_id="s"))
    _save(pg_conn, bob, Job(key=key, title="E", url="https://bob.example/alive",
                             source_name="S", source_id="s"))

    def fake_http_head(url, **kwargs):
        status = 404 if url == "https://alice.example/dead" else 200
        return type("Resp", (), {"status_code": status})()

    removed = checker.check_job_urls(pg_conn, http_head=fake_http_head, user_id=None)

    alice_removed = pg_conn.execute(
        "SELECT removed_at FROM jobs WHERE user_id = %s AND key = %s", (alice, key),
    ).fetchone()[0]
    bob_removed = pg_conn.execute(
        "SELECT removed_at FROM jobs WHERE user_id = %s AND key = %s", (bob, key),
    ).fetchone()[0]

    assert removed == 1
    assert alice_removed is not None
    assert bob_removed is None


def test_revoke_invite_by_a_different_admin_returns_false(pg_conn, two_users):
    alice, bob = two_users
    invite = db.create_invite(pg_conn, "target@test.local", alice)
    token = str(invite["token"])

    assert db.revoke_invite(pg_conn, bob, token) is False
    assert db.get_invite(pg_conn, token)["used_at"] is None
    assert db.claim_invite(pg_conn, token) is True  # untouched by bob's attempt


def test_resend_invite_by_a_different_admin_returns_none(pg_conn, two_users):
    alice, bob = two_users
    invite = db.create_invite(pg_conn, "target2@test.local", alice)
    token = str(invite["token"])

    assert db.resend_invite(pg_conn, bob, token) is None
    assert db.claim_invite(pg_conn, token) is True  # original invite still valid


def test_status_history_is_kept_per_owner(pg_conn, two_users):
    alice, bob = two_users
    _save(pg_conn, alice)
    _save(pg_conn, bob)
    db.set_job_status(pg_conn, alice, KEY, "applied")
    db.set_job_status(pg_conn, bob, KEY, "rejected")
    history = db.get_job_status_history(pg_conn, [(alice, KEY), (bob, KEY)])
    assert [e["status"] for e in history[(alice, KEY)]] == ["applied"]
    assert [e["status"] for e in history[(bob, KEY)]] == ["rejected"]


# --- #326: sessions belong to one user ---------------------------------------

def test_a_session_id_is_not_valid_for_another_user(pg_conn, two_users):
    alice, bob = two_users
    sid = db.create_session(pg_conn, alice)
    assert not db.session_is_valid(pg_conn, bob, sid, max_age_s=604800, idle_s=0)


def test_deleting_another_users_session_does_nothing(pg_conn, two_users):
    alice, bob = two_users
    sid = db.create_session(pg_conn, alice)
    db.delete_session(pg_conn, bob, sid)
    assert db.session_is_valid(pg_conn, alice, sid, max_age_s=604800, idle_s=0)


def test_revoking_all_sessions_only_touches_the_caller(pg_conn, two_users):
    alice, bob = two_users
    alice_sid = db.create_session(pg_conn, alice)
    db.create_session(pg_conn, bob)
    db.delete_user_sessions(pg_conn, bob)
    assert db.session_is_valid(pg_conn, alice, alice_sid, max_age_s=604800, idle_s=0)
    assert db.count_user_sessions(pg_conn, bob) == 0


# --- #335: a verified digest recipient belongs to one user -------------------

def test_verifying_a_recipient_for_one_user_does_not_verify_it_for_another(pg_conn, two_users):
    alice, bob = two_users
    db.mark_recipient_verified(pg_conn, alice, "friend@example.com")
    assert db.get_verified_recipients(pg_conn, bob) == set()
