import psycopg
from alembic.config import Config

from alembic import command
from app import db


def _cfg(dsn: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", dsn.replace("postgresql://", "postgresql+psycopg://", 1))
    return cfg


def test_migration_0003_assigns_ownerless_jobs_to_the_first_admin(pg_dsn):
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0002")
    try:
        with psycopg.connect(pg_dsn) as conn:
            admin = db.create_user(conn, "admin", "admin@test.local", "x", role="admin")
            conn.execute(
                "INSERT INTO jobs (key, title, url, source_name, first_seen_at) "
                "VALUES ('lever:legacy', 'T', 'https://x.test', 'S', '2026-01-01T00:00:00+00:00')"
            )
            conn.commit()
        command.upgrade(cfg, "head")
        with psycopg.connect(pg_dsn) as conn:
            owner = conn.execute(
                "SELECT user_id::text FROM jobs WHERE key = 'lever:legacy'"
            ).fetchone()[0]
        assert owner == admin["id"]
    finally:
        command.upgrade(cfg, "head")


def test_migration_0003_without_an_admin_holds_ownerless_jobs_instead_of_deleting(pg_dsn):
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0002")
    try:
        with psycopg.connect(pg_dsn) as conn:
            conn.execute(
                "INSERT INTO jobs (key, title, url, source_name, first_seen_at) "
                "VALUES ('lever:orphan', 'T', 'https://x.test', 'S', '2026-01-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO job_status_history (job_key, status, changed_at) "
                "VALUES ('lever:orphan', 'applied', '2026-01-01T00:00:00+00:00')"
            )
            conn.commit()

        command.upgrade(cfg, "head")

        with psycopg.connect(pg_dsn) as conn:
            jobs_count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            unowned_row = conn.execute(
                "SELECT key FROM jobs_unowned WHERE key = 'lever:orphan'"
            ).fetchone()
            assert jobs_count == 0
            assert unowned_row is not None

            admin = db.seed_admin_if_empty(
                conn, "admin", "admin@test.local", "x", "", 587, "", "", "",
            )

            owner = conn.execute(
                "SELECT user_id::text FROM jobs WHERE key = 'lever:orphan'"
            ).fetchone()
            assert owner is not None
            assert owner[0] == admin["id"]

            history_owner = conn.execute(
                "SELECT user_id::text FROM job_status_history WHERE job_key = 'lever:orphan'"
            ).fetchone()
            assert history_owner is not None
            assert history_owner[0] == admin["id"]

            remaining_jobs = conn.execute("SELECT COUNT(*) FROM jobs_unowned").fetchone()[0]
            remaining_history = conn.execute(
                "SELECT COUNT(*) FROM job_status_history_unowned"
            ).fetchone()[0]
            assert remaining_jobs == 0
            assert remaining_history == 0
    finally:
        command.upgrade(cfg, "head")


def test_migration_0007_lowercases_emails_and_skips_collisions(pg_dsn):
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0006")
    try:
        with psycopg.connect(pg_dsn) as conn:
            for name, email in [
                ("mixed", " Mixed@Example.COM "),
                ("clash_a", "Clash@x.test"),
                ("clash_b", "clash@x.test"),
                ("plain", "plain@x.test"),
            ]:
                conn.execute(
                    "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, 'x')",
                    (name, email),
                )
            admin_id = conn.execute("SELECT id FROM users WHERE username = 'plain'").fetchone()[0]
            conn.execute(
                "INSERT INTO invite_tokens (email, created_by, expires_at) "
                "VALUES ('Invitee@X.test', %s, NOW() + interval '1 day')",
                (admin_id,),
            )
            conn.commit()

        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0006")  # no-op downgrade...
        command.upgrade(cfg, "head")    # ...and re-running is idempotent

        with psycopg.connect(pg_dsn) as conn:
            emails = dict(conn.execute("SELECT username, email FROM users").fetchall())
            invite_email = conn.execute("SELECT email FROM invite_tokens").fetchone()[0]
        assert emails["mixed"] == "mixed@example.com"
        assert emails["plain"] == "plain@x.test"
        # Collision: the mixed-case row is left alone rather than breaking UNIQUE.
        assert emails["clash_a"] == "Clash@x.test"
        assert emails["clash_b"] == "clash@x.test"
        assert invite_email == "invitee@x.test"
    finally:
        command.upgrade(cfg, "head")


def test_migration_0008_repairs_findly_urls_and_invalid_source_ids(pg_dsn):
    import json as _json
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0007")
    try:
        with psycopg.connect(pg_dsn) as conn:
            user = db.create_user(conn, "u0008", "u0008@test.local", "x")
            rows = [
                ("goodid000001", "findly", {"type": "findly", "id": "goodid000001", "name": "Bare",
                                            "org_id": "1", "career_site_url": "careers.aah.org"}),
                ("goodid000002", "findly", {"type": "findly", "id": "goodid000002", "name": "Js",
                                            "org_id": "1", "career_site_url": "javascript:alert(1)"}),
                ("goodid000003", "findly", {"type": "findly", "id": "goodid000003", "name": "Ok",
                                            "org_id": "1", "career_site_url": "https://ok.example"}),
                ("../bad id", "greenhouse", {"type": "greenhouse", "id": "../bad id", "name": "Bad",
                                             "board_token": "g"}),
            ]
            for sid, typ, config in rows:
                conn.execute(
                    "INSERT INTO sources (id, user_id, type, name, config) VALUES (%s, %s, %s, %s, %s)",
                    (sid, user["id"], typ, config["name"], _json.dumps(config)),
                )
            conn.execute(
                "INSERT INTO jobs (key, title, url, source_name, source_id, first_seen_at, user_id) "
                "VALUES ('k', 'T', 'https://x.test', 'Bad', '../bad id', NOW()::text, %s)",
                (user["id"],),
            )
            conn.commit()
        command.upgrade(cfg, "0008")
        with psycopg.connect(pg_dsn) as conn:
            urls = dict(conn.execute(
                "SELECT name, config->>'career_site_url' FROM sources WHERE type = 'findly'"
            ).fetchall())
            bad = conn.execute("SELECT id, config->>'id' FROM sources WHERE name = 'Bad'").fetchone()
            job_source = conn.execute("SELECT source_id FROM jobs WHERE key = 'k'").fetchone()[0]
            sources = db.list_sources(conn, user["id"])  # every row loads cleanly now
        assert urls == {"Bare": "https://careers.aah.org", "Js": "https://alert(1)", "Ok": "https://ok.example"}
        assert bad[0] == bad[1] and bad[0] != "../bad id"
        assert _re_id(bad[0])
        assert job_source == bad[0]
        assert len(sources) == 4
    finally:
        command.upgrade(cfg, "head")


def _re_id(value: str) -> bool:
    import re
    return re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def test_migration_0009_adds_user_sessions_and_downgrades_cleanly(pg_dsn):
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0008")
    try:
        with psycopg.connect(pg_dsn) as conn:
            assert conn.execute("SELECT to_regclass('public.user_sessions')").fetchone()[0] is None
        command.upgrade(cfg, "0009")
        with psycopg.connect(pg_dsn) as conn:
            user = db.create_user(conn, "u0009", "u0009@test.local", "x")
            sid = db.create_session(conn, user["id"])
            assert db.session_is_valid(conn, user["id"], sid, max_age_s=604800, idle_s=0)
    finally:
        command.upgrade(cfg, "head")


def test_migration_0010_adds_digest_recipients_and_downgrades_cleanly(pg_dsn):
    cfg = _cfg(pg_dsn)
    command.downgrade(cfg, "0009")
    try:
        with psycopg.connect(pg_dsn) as conn:
            assert conn.execute("SELECT to_regclass('public.digest_recipients')").fetchone()[0] is None
        command.upgrade(cfg, "0010")
        with psycopg.connect(pg_dsn) as conn:
            user = db.create_user(conn, "u0010", "u0010@test.local", "x")
            db.mark_recipient_verified(conn, user["id"], "f@example.com")
            assert db.get_verified_recipients(conn, user["id"]) == {"f@example.com"}
    finally:
        command.upgrade(cfg, "head")
