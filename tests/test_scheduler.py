import logging
import ssl
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app import db, orchestrator, scheduler
from app.digest import Digest
from app.models import Job
from app.web.auth import hash_password

# Reusable greenhouse source dict for E2E tests
_GH_SOURCE_DICT = {"id": "s1", "name": "Acme", "type": "greenhouse", "board_token": "acme"}


def _seed_user(conn, username="testuser"):
    """Create a test admin user and return their user_id string."""
    return db.create_user(conn, username, f"{username}@test.local", hash_password("pw"), role="admin")["id"]


def _configure(conn, user_id, email_days="mon,tue,wed,thu,fri,sat,sun", resend_jobs=False, email_to="to@x.test"):
    db.save_settings(conn, user_id, "smtp.example.com", 587, "user", "from@x.test")
    db.save_preferences(conn, user_id, email_days, resend_jobs, email_to)


def _seed_gh_source(conn, user_id):
    """Seed a single Greenhouse source for the given user."""
    from app.config import GreenhouseSource
    source = GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")
    db.add_source(conn, user_id, source)
    return source


def test_run_and_notify_sends_email_when_digest_present(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": ["Bad Co"], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary) as mock_run_once, \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_run_once.assert_called_once()
        mock_digest.assert_called_once()
        call_args, call_kwargs = mock_digest.call_args
        assert call_args == ([], ["Bad Co"], "new job")
        assert call_kwargs["statuses"] == {}
        assert call_kwargs["jobs_url"] is None
        assert "searched_at" in call_kwargs
        mock_send.assert_called_once_with(
            "smtp.example.com", 587, "user", "secret", "from@x.test", ["to@x.test"], "Subj", "<p>Body</p>",
        )
    finally:
        pool.close()


def test_run_and_notify_forces_checkin_on_sunday_when_preference_is_on(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setattr(scheduler, "_today_code", lambda tz: "sun")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            db.save_preferences(
                conn, user_id, "mon,tue,wed,thu,fri,sat,sun", False, "to@x.test",
                send_weekly_checkin=True,
            )

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest:
            scheduler.run_and_notify(pool)

        assert mock_digest.call_args.kwargs["force_checkin"] is True
        assert mock_digest.call_args.kwargs["source_count"] == 0
    finally:
        pool.close()


def test_run_and_notify_does_not_force_checkin_when_preference_is_off(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setattr(scheduler, "_today_code", lambda tz: "sun")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)  # send_weekly_checkin defaults to False

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=None) as mock_digest:
            scheduler.run_and_notify(pool)

        assert mock_digest.call_args.kwargs["force_checkin"] is False
    finally:
        pool.close()


def test_run_and_notify_does_not_force_checkin_on_a_non_sunday_even_when_preference_is_on(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setattr(scheduler, "_today_code", lambda tz: "mon")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            db.save_preferences(
                conn, user_id, "mon,tue,wed,thu,fri,sat,sun", False, "to@x.test",
                send_weekly_checkin=True,
            )

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=None) as mock_digest:
            scheduler.run_and_notify(pool)

        assert mock_digest.call_args.kwargs["force_checkin"] is False
    finally:
        pool.close()


def test_run_and_notify_skips_email_when_digest_is_none(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": []})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=None), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_not_called()
    finally:
        pool.close()


def test_run_and_notify_swallows_email_send_failures(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": ["Bad Co"], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email", side_effect=RuntimeError("smtp exploded")):
            scheduler.run_and_notify(pool)  # must not raise
    finally:
        pool.close()


def test_run_and_notify_does_not_crash_when_smtp_password_unset(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": ["Bad Co"], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_called_once()
        assert mock_send.call_args[0][3] == ""
    finally:
        pool.close()


def test_run_and_notify_scans_and_skips_only_email_when_no_settings_configured(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
        # No settings seeded → db.get_settings returns None

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": ["Bad Co"], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary) as mock_run_once, \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)  # must not raise

        mock_run_once.assert_called_once()  # scan still happens, matching today's behavior
        mock_send.assert_not_called()
    finally:
        pool.close()


def test_run_and_notify_skips_entire_run_when_no_days_selected(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, email_days="")

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once") as mock_run_once, \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_run_once.assert_not_called()
        mock_send.assert_not_called()
    finally:
        pool.close()


def test_run_and_notify_force_bypasses_day_gate(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, email_days="")

        fake_summary = type("S", (), {"new_jobs": [], "failed_sources": []})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary) as mock_run_once, \
             patch("app.scheduler.digest.build_digest", return_value=None):
            scheduler.run_and_notify(pool, force=True)

        mock_run_once.assert_called_once()
    finally:
        pool.close()


def test_run_and_notify_skips_email_when_no_recipients_configured(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, email_to="")

        fake_job = Job(key="job-a", title="A", url="https://x.test/a", source_name="s")
        fake_summary = type("S", (), {"new_jobs": [fake_job], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_not_called()
    finally:
        pool.close()


def test_run_and_notify_splits_comma_separated_recipients(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, email_to="a@x.test, b@x.test")

        fake_job = Job(key="job-a", title="A", url="https://x.test/a", source_name="s")
        fake_summary = type("S", (), {"new_jobs": [fake_job], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        assert mock_send.call_args[0][5] == ["a@x.test", "b@x.test"]
    finally:
        pool.close()


def test_run_and_notify_uses_found_jobs_and_generic_label_when_resend_enabled(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, resend_jobs=True)

        fake_job = Job(key="job-a", title="A", url="https://x.test/a", source_name="s")
        fake_summary = type("S", (), {
            "new_jobs": [], "found_jobs": [fake_job], "failed_sources": [], "run_id": 1,
        })()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        call_args, call_kwargs = mock_digest.call_args
        assert call_args == ([fake_job], [], "job")
        assert call_kwargs["statuses"] == {}
        mock_send.assert_called_once()
    finally:
        pool.close()


def test_run_and_notify_passes_emailed_keys_to_digest_when_resend_enabled(pg_dsn, monkeypatch):
    """Regression: when resend=ON, build_digest must receive emailed_keys so it
    can split each company section into Newly/Already identified."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, resend_jobs=True)

            # Save and mark job-a as previously emailed; job-b is new (never emailed).
            run_id = db.start_run(conn)
            old_job = Job(key="job-a", title="Old", url="https://x.test/a", source_name="s")
            new_job = Job(key="job-b", title="New", url="https://x.test/b", source_name="s")
            db.save_jobs(conn, [old_job, new_job], run_id, user_id=user_id)
            db.mark_emailed(conn, user_id, ["job-a"])

        fake_summary = type("S", (), {
            "new_jobs": [new_job],
            "found_jobs": [old_job, new_job],
            "failed_sources": [],
            "run_id": run_id,
        })()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)

        _, call_kwargs = mock_digest.call_args
        assert "emailed_keys" in call_kwargs
        assert call_kwargs["emailed_keys"] == {"job-a"}
    finally:
        pool.close()


def test_run_and_notify_passes_emailed_keys_none_when_resend_disabled(pg_dsn, monkeypatch):
    """When resend=OFF, emailed_keys must be None so the flat layout is used."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, resend_jobs=False)

        job = Job(key="job-a", title="A", url="https://x.test/a", source_name="s")
        fake_summary = type("S", (), {
            "new_jobs": [job], "found_jobs": [job], "failed_sources": [], "run_id": 1,
        })()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)

        _, call_kwargs = mock_digest.call_args
        assert call_kwargs.get("emailed_keys") is None
    finally:
        pool.close()


def test_run_and_notify_marks_new_jobs_emailed_after_a_successful_send(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            run_id = db.start_run(conn)
            job = Job(key="k1", title="Engineer", url="https://x.test/1", source_name="s")
            db.save_jobs(conn, [job], run_id, user_id=user_id)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])

        fake_summary = type("S", (), {"new_jobs": [job], "failed_sources": [], "run_id": run_id})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)

        with pool.connection() as conn:
            assert db.list_jobs(conn)[0]["emailed_at"] is not None
    finally:
        pool.close()


def test_run_and_notify_does_not_mark_emailed_when_send_fails(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            run_id = db.start_run(conn)
            job = Job(key="k1", title="Engineer", url="https://x.test/1", source_name="s")
            db.save_jobs(conn, [job], run_id, user_id=user_id)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])

        fake_summary = type("S", (), {"new_jobs": [job], "failed_sources": [], "run_id": run_id})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email", side_effect=RuntimeError("smtp exploded")):
            scheduler.run_and_notify(pool)  # must not raise

        with pool.connection() as conn:
            assert db.list_jobs(conn)[0]["emailed_at"] is None
    finally:
        pool.close()


def test_run_and_notify_marks_resent_jobs_emailed_when_resend_enabled(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, resend_jobs=True)
            run_id = db.start_run(conn)
            old_job = Job(key="k1", title="Engineer", url="https://x.test/1", source_name="s")
            db.save_jobs(conn, [old_job], run_id, user_id=user_id)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])

        fake_summary = type("S", (), {
            "new_jobs": [], "found_jobs": [old_job], "failed_sources": [], "run_id": run_id,
        })()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)

        with pool.connection() as conn:
            assert db.list_jobs(conn)[0]["emailed_at"] is not None
    finally:
        pool.close()


def test_run_and_notify_end_to_end_stays_silent_on_clean_run(pg_dsn, monkeypatch):
    # Real orchestrator + real digest builder, only the network boundary
    # (adapter fetch, email send) is faked. Covers the "no new jobs, no
    # failures -> no email" path with real objects, not the fully-mocked
    # wiring the other tests in this file use.
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setitem(orchestrator.ADAPTERS, "greenhouse", lambda source: [])
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            _seed_gh_source(conn, user_id)

        with patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_not_called()
    finally:
        pool.close()


def test_run_and_notify_end_to_end_sends_real_digest_for_a_new_job(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    job = Job(key="gh:1", title="<Engineer>", url="https://acme.test/1", company="Acme", source_name="Acme")
    monkeypatch.setitem(orchestrator.ADAPTERS, "greenhouse", lambda source: [job])
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            _seed_gh_source(conn, user_id)

        with patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_called_once()
        html_body = mock_send.call_args[0][7]
        assert "&lt;Engineer&gt;" in html_body  # real digest builder escapes it
        assert "<Engineer>" not in html_body
        with pool.connection() as conn:
            assert db.list_jobs(conn)[0]["emailed_at"] is not None
    finally:
        pool.close()


def test_run_and_notify_includes_source_and_existing_status_in_real_digest(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id, resend_jobs=True)
            _seed_gh_source(conn, user_id)
            run_id = db.start_run(conn)
            job = Job(key="k1", title="Engineer", url="https://x.test/1", company="Acme", source_name="Acme Board")
            db.save_jobs(conn, [job], run_id, user_id=user_id)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])
            db.set_job_status(conn, user_id, "k1", "not_interested")
        monkeypatch.setitem(orchestrator.ADAPTERS, "greenhouse", lambda source: [job])

        with patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_called_once()
        html_body = mock_send.call_args[0][7]
        assert "Acme Board" in html_body
        assert "Not Interested" in html_body
    finally:
        pool.close()


def test_run_and_notify_includes_jobs_link_when_public_base_url_is_set(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://careerspyder.example.com")
    job = Job(key="gh:1", title="Engineer", url="https://acme.test/1", company="Acme", source_name="Acme")
    monkeypatch.setitem(orchestrator.ADAPTERS, "greenhouse", lambda source: [job])
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            _seed_gh_source(conn, user_id)

        with patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        html_body = mock_send.call_args[0][7]
        assert 'href="https://careerspyder.example.com/jobs"' in html_body
    finally:
        pool.close()


def test_run_and_notify_omits_jobs_link_when_public_base_url_is_unset(pg_dsn, monkeypatch):
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    job = Job(key="gh:1", title="Engineer", url="https://acme.test/1", company="Acme", source_name="Acme")
    monkeypatch.setitem(orchestrator.ADAPTERS, "greenhouse", lambda source: [job])
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            _seed_gh_source(conn, user_id)

        with patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        html_body = mock_send.call_args[0][7]
        assert "View all jobs" not in html_body
    finally:
        pool.close()


def test_run_and_notify_rescues_jobs_dropped_by_a_prior_crash(pg_dsn, monkeypatch):
    """Jobs saved in a prior run but never emailed (crash window) must be included
    in the next digest even though they are not new."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            run_id = db.start_run(conn, user_id=user_id)
            stranded = Job(key="stranded-1", title="Old Job", url="https://x.test/s", source_name="s")
            db.save_jobs(conn, [stranded], run_id, user_id=user_id)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])
            # Simulate crash: save_jobs committed, mark_emailed never ran.  emailed_at IS NULL.

        # This run finds no new jobs.
        fake_summary = type("S", (), {"new_jobs": [], "found_jobs": [], "failed_sources": [], "run_id": run_id})()

        captured: list = []
        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)
            call_args, _ = mock_digest.call_args
            captured.extend(call_args[0])

        assert any(j.key == "stranded-1" for j in captured)
        # And it should now be marked emailed.
        with pool.connection() as conn:
            assert db.list_jobs(conn)[0]["emailed_at"] is not None
    finally:
        pool.close()


def test_run_and_notify_does_not_double_add_jobs_already_in_jobs_to_send(pg_dsn, monkeypatch):
    """New jobs from the current run should not appear twice even though
    get_unemailed_jobs also returns them."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_id = _seed_user(conn)
            _configure(conn, user_id)
            run_id = db.start_run(conn)
            new_job = Job(key="new-1", title="New Job", url="https://x.test/n", source_name="s")
            db.save_jobs(conn, [new_job], run_id, user_id=user_id)

        fake_summary = type("S", (), {"new_jobs": [new_job], "found_jobs": [new_job], "failed_sources": [], "run_id": run_id})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")) as mock_digest, \
             patch("app.scheduler.emailer.send_email"):
            scheduler.run_and_notify(pool)
            call_args, _ = mock_digest.call_args

        sent_keys = [j.key for j in call_args[0]]
        assert sent_keys.count("new-1") == 1
    finally:
        pool.close()


def test_run_and_notify_non_admin_user_uses_admin_smtp(pg_dsn, monkeypatch):
    """Non-admin user with empty SMTP in their own settings row should use admin SMTP."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            admin_id = _seed_user(conn, "admin")
            db.save_settings(conn, admin_id, "smtp.example.com", 587, "user", "from@x.test")
            db.save_preferences(conn, admin_id, "mon,tue,wed,thu,fri,sat,sun", False, "admin@x.test")

            member = db.create_user(conn, "bob", "bob@x.test", hash_password("pw"), role="member")
            member_id = member["id"]
            db._seed_settings(conn, member_id, "", 587, "", "", "")
            db.save_preferences(conn, member_id, "mon,tue,wed,thu,fri,sat,sun", False, "bob@x.test")

        fake_job = Job(key="job-x", title="Engineer", url="https://x.test/x", source_name="s")
        fake_summary = type("S", (), {"new_jobs": [fake_job], "found_jobs": [fake_job], "failed_sources": [], "run_id": 1})()

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={member_id: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=Digest("Subj", "<p>Body</p>")), \
             patch("app.scheduler.emailer.send_email") as mock_send:
            scheduler.run_and_notify(pool)

        mock_send.assert_called_once()
        args = mock_send.call_args[0]
        assert args[0] == "smtp.example.com"   # admin SMTP host
        assert args[4] == "from@x.test"         # admin from-address
        assert args[5] == ["bob@x.test"]         # member's own recipients
    finally:
        pool.close()


def test_run_and_notify_reconciles_jobs_for_a_user_with_no_sources_left(pg_dsn, monkeypatch):
    """Regression: a user whose last source was deleted has no entry in
    list_all_sources_by_user, but their previously-scraped jobs still need to
    be marked removed the same way orchestrator.run_once's reconcile_jobs
    call would have done before the run_once -> _record_empty_run swap."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_a = _seed_user(conn, "usera")
            _configure(conn, user_a)

            user_b = _seed_user(conn, "userb")
            _configure(conn, user_b)
            run_id = db.start_run(conn, user_id=user_b)
            gone_job = Job(key="gone-1", title="Old", url="https://x.test/gone",
                            source_name="s", source_id="gone")
            db.save_jobs(conn, [gone_job], run_id, user_id=user_b)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])

        fake_summary = type("S", (), {
            "new_jobs": [], "found_jobs": [], "failed_sources": [], "run_id": 1,
        })()

        # Only user_a has sources -- user_b has none, matching list_all_sources_by_user's
        # "returns only users with >=1 source" contract.
        with patch("app.scheduler.db.list_all_sources_by_user", return_value={user_a: []}), \
             patch("app.scheduler.orchestrator.run_once", return_value=fake_summary), \
             patch("app.scheduler.digest.build_digest", return_value=None):
            scheduler.run_and_notify(pool)

        with pool.connection() as conn:
            removed_at = conn.execute(
                "SELECT removed_at FROM jobs WHERE user_id = %s AND key = 'gone-1'", (user_b,),
            ).fetchone()[0]
        assert removed_at is not None
    finally:
        pool.close()


def test_run_and_notify_reconciles_jobs_when_no_user_has_sources(pg_dsn, monkeypatch):
    """Same regression as above, but for the all-empty branch (no user has
    any sources at all) -- _record_empty_run must not be the only thing that
    happens; existing users' active jobs still need reconciling."""
    from psycopg_pool import ConnectionPool
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pool.connection() as conn:
            user_b = _seed_user(conn, "userb")
            _configure(conn, user_b)
            run_id = db.start_run(conn, user_id=user_b)
            gone_job = Job(key="gone-2", title="Old", url="https://x.test/gone2",
                            source_name="s", source_id="gone")
            db.save_jobs(conn, [gone_job], run_id, user_id=user_b)
            db.finish_run(conn, run_id, new_job_count=1, failed_sources=[])

        with patch("app.scheduler.db.list_all_sources_by_user", return_value={}):
            scheduler.run_and_notify(pool)

        with pool.connection() as conn:
            removed_at = conn.execute(
                "SELECT removed_at FROM jobs WHERE user_id = %s AND key = 'gone-2'", (user_b,),
            ).fetchone()[0]
        assert removed_at is not None
    finally:
        pool.close()


def test_reconcile_users_with_no_sources_rechecks_under_lock_before_reconciling(monkeypatch):
    """A user whose source appears mid-loop (a concurrent Run now / source add
    racing the scheduled loop, Task 3) must be skipped: sources_by_user is a
    snapshot taken before this loop runs, so it can be stale by the time we
    get to a given candidate user."""
    monkeypatch.setattr(scheduler.db, "list_users_with_active_jobs", lambda conn: {"b"})
    monkeypatch.setattr(scheduler.db, "list_sources", lambda conn, uid: ["fresh-source"])
    reconciled = []
    monkeypatch.setattr(
        scheduler.db, "reconcile_jobs",
        lambda conn, user_id, active_keys, secondary_ids, secondary_keys: reconciled.append(user_id),
    )
    scheduler._reconcile_users_with_no_sources("conn", {})
    assert reconciled == []


def test_reconcile_users_with_no_sources_reconciles_when_still_empty(monkeypatch):
    monkeypatch.setattr(scheduler.db, "list_users_with_active_jobs", lambda conn: {"b"})
    monkeypatch.setattr(scheduler.db, "list_sources", lambda conn, uid: [])
    reconciled = []
    monkeypatch.setattr(
        scheduler.db, "reconcile_jobs",
        lambda conn, user_id, active_keys, secondary_ids, secondary_keys: reconciled.append(user_id),
    )
    scheduler._reconcile_users_with_no_sources("conn", {})
    assert reconciled == ["b"]


def test_create_scheduler_registers_daily_cron_job(pg_dsn):
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        sched = scheduler.create_scheduler(pool, run_cron="0 8 * * *", tz="UTC")
        try:
            jobs = sched.get_jobs()
            assert len(jobs) == 1
            assert jobs[0].id == "daily_run"
            assert jobs[0].args == (pool, "UTC")
        finally:
            sched.shutdown()
    finally:
        pool.close()


def test_create_scheduler_raises_on_invalid_cron(pg_dsn):
    import pytest
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        with pytest.raises(ValueError):
            scheduler.create_scheduler(pool, run_cron="not a cron", tz="UTC")
    finally:
        pool.close()


def test_create_scheduler_sets_misfire_grace_time_to_one_hour(pg_dsn):
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(pg_dsn, min_size=1, max_size=2, open=True)
    try:
        sched = scheduler.create_scheduler(pool, run_cron="0 7 * * *", tz="UTC")
        try:
            job = sched.get_job("daily_run")
            assert job.misfire_grace_time == 3600
        finally:
            sched.shutdown()
    finally:
        pool.close()


class _FakePool:
    def connection(self):
        from contextlib import nullcontext
        return nullcontext(object())


def _catch_up(monkeypatch, *, last_run, now, run_cron="0 8 * * *", tz="UTC"):
    started = []

    class _FakeThread:
        def __init__(self, target, args, daemon, name):
            self.target, self.args = target, args

        def start(self):
            started.append(self)

    monkeypatch.setattr(scheduler.db, "get_last_run_date", lambda conn, tz: last_run)
    monkeypatch.setattr(scheduler.threading, "Thread", _FakeThread)
    fired = scheduler.catch_up_missed_run(_FakePool(), run_cron, tz, now=now)
    assert fired == bool(started)
    return fired


def test_catch_up_fires_when_no_run_today_and_cron_hour_passed(monkeypatch):
    from datetime import UTC, date, datetime
    now = datetime(2026, 9, 22, 9, 0, tzinfo=UTC)
    assert _catch_up(monkeypatch, last_run=date(2026, 9, 21), now=now) is True
    assert _catch_up(monkeypatch, last_run=None, now=now) is True


def test_catch_up_skips_when_already_ran_today(monkeypatch):
    from datetime import UTC, date, datetime
    now = datetime(2026, 9, 22, 9, 0, tzinfo=UTC)
    assert _catch_up(monkeypatch, last_run=date(2026, 9, 22), now=now) is False


def test_catch_up_skips_before_cron_hour(monkeypatch):
    from datetime import UTC, datetime
    now = datetime(2026, 9, 22, 7, 59, tzinfo=UTC)
    assert _catch_up(monkeypatch, last_run=None, now=now) is False


def test_catch_up_fires_when_cron_hour_is_not_a_plain_integer(monkeypatch):
    from datetime import UTC, datetime
    now = datetime(2026, 9, 22, 1, 0, tzinfo=UTC)
    assert _catch_up(monkeypatch, last_run=None, now=now, run_cron="0 */6 * * *") is True


def test_catch_up_defaults_now_to_the_configured_timezone(monkeypatch):
    # With no `now`, the cron-hour check must use the configured tz — not the
    # host's naive local time — so a UTC config compares against UTC hours.
    from datetime import UTC, datetime
    hour = datetime.now(UTC).hour
    assert _catch_up(monkeypatch, last_run=None, now=None, run_cron=f"0 {hour} * * *") is True


# --- only_user_id scoping (M3): a member's "Run now" must run just their sources ---

class _FakePool:
    @contextmanager
    def connection(self):
        yield "conn"


def test_run_and_notify_only_user_id_runs_just_that_user(monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler.db, "list_all_sources_by_user", lambda conn: {"a": ["sa"], "b": ["sb"]})
    monkeypatch.setattr(scheduler, "_run_user", lambda conn, uid, sources, tz, force: ran.append((uid, sources)))
    scheduler.run_and_notify(_FakePool(), only_user_id="b")
    assert ran == [("b", ["sb"])]


def test_run_and_notify_only_user_id_without_sources_records_an_empty_run(monkeypatch):
    recorded = []
    reconciled = []
    monkeypatch.setattr(scheduler.db, "list_all_sources_by_user", lambda conn: {"a": ["sa"]})
    monkeypatch.setattr(scheduler, "_run_user", lambda *args: pytest.fail("no sources, nothing to run"))
    monkeypatch.setattr(scheduler, "_record_empty_run", lambda conn, user_id=None: recorded.append(user_id))
    monkeypatch.setattr(scheduler.db, "list_sources", lambda conn, uid: [])
    monkeypatch.setattr(
        scheduler.db, "reconcile_jobs",
        lambda conn, user_id, active_keys, secondary_ids, secondary_keys: reconciled.append(user_id),
    )
    scheduler.run_and_notify(_FakePool(), only_user_id="b")
    assert recorded == ["b"]
    assert reconciled == ["b"]


def test_run_and_notify_only_user_id_no_sources_rechecks_under_lock_before_reconciling(monkeypatch):
    """Task 3 made a member's Run now able to run concurrently (BackgroundTasks
    thread) with the scheduled loop, so sources_by_user (a snapshot) can be
    stale by the time we get here. If this same user's source shows up by
    then, their active job must not be reconciled away."""
    recorded = []
    reconciled = []
    monkeypatch.setattr(scheduler.db, "list_all_sources_by_user", lambda conn: {"a": ["sa"]})
    monkeypatch.setattr(scheduler, "_run_user", lambda *args: pytest.fail("no sources, nothing to run"))
    monkeypatch.setattr(scheduler, "_record_empty_run", lambda conn, user_id=None: recorded.append(user_id))
    monkeypatch.setattr(scheduler.db, "list_sources", lambda conn, uid: ["fresh-source"])
    monkeypatch.setattr(
        scheduler.db, "reconcile_jobs",
        lambda conn, user_id, active_keys, secondary_ids, secondary_keys: reconciled.append(user_id),
    )
    scheduler.run_and_notify(_FakePool(), only_user_id="b")
    assert recorded == ["b"]
    assert reconciled == []


def test_run_completes_when_smtp_certificate_is_rejected(monkeypatch, caplog):
    # scheduler.logger may not propagate to the root handler caplog installs;
    # monkeypatch restores whatever it was after the test.
    monkeypatch.setattr(scheduler.logger, "propagate", True)
    # Alembic's fileConfig() (run by the pg_dsn fixture in earlier tests)
    # disables pre-existing loggers; re-enable for this test only.
    monkeypatch.setattr(scheduler.logger, "disabled", False)

    with caplog.at_level(logging.ERROR, logger="app.scheduler"):
        monkeypatch.setattr(scheduler.db, "get_settings", lambda conn, uid: {
            "email_days": None, "resend_jobs": False, "email_to": "t@x.test",
            "digest_exclude_statuses": "", "digest_max_per_company": 0,
        })
        monkeypatch.setattr(scheduler.orchestrator, "run_once", lambda conn, sources, **kw: type(
            "S", (), {"run_id": 1, "new_jobs": [], "found_jobs": [], "failed_sources": []})())
        for name in ("get_unemailed_jobs", "list_jobs"):
            monkeypatch.setattr(scheduler.db, name, lambda *a, **k: [])
        monkeypatch.setattr(scheduler.db, "get_job_statuses", lambda *a, **k: {})
        monkeypatch.setattr(scheduler.digest, "build_digest", lambda *a, **k: Digest("s", "<p>b</p>"))
        monkeypatch.setattr(scheduler.db, "get_admin_smtp_settings", lambda conn: {
            "smtp_host": "smtp.test", "smtp_port": 587, "smtp_user": "u", "email_from": "f@x.test"})
        # An admin owner, so recipient verification (#335) leaves the list as is.
        monkeypatch.setattr(scheduler.db, "get_user_by_id", lambda conn, uid: {
            "id": uid, "email": "u1@x.test", "role": "admin"})

        def reject(*a, **k):
            raise ssl.SSLCertVerificationError("certificate verify failed: self-signed certificate")

        monkeypatch.setattr(scheduler.emailer, "send_email", reject)
        scheduler._run_user("conn", "u1", [], "UTC", force=True)   # must not raise

    failures = [r for r in caplog.records if "Failed to send digest email" in r.getMessage()]
    assert len(failures) == 1
    assert failures[0].exc_info is not None
    assert isinstance(failures[0].exc_info[1], ssl.SSLCertVerificationError)
    assert "certificate verify failed" in caplog.text
