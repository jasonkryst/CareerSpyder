import logging
import os
import threading
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from psycopg_pool import ConnectionPool

from app import db, digest, digest_recipients, emailer, orchestrator

logger = logging.getLogger(__name__)

_DAY_CODES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _resolve_tz(tz: str):
    # "UTC" is special-cased the same way apscheduler.util.astimezone does,
    # so this never requires the optional `tzdata` package to be installed.
    return UTC if tz == "UTC" else ZoneInfo(tz)


def _today_code(tz: str) -> str:
    return _DAY_CODES[datetime.now(_resolve_tz(tz)).weekday()]


def _run_user(conn, user_id: str, sources: list, tz: str, force: bool) -> None:
    settings = db.get_settings(conn, user_id)
    # NULL means the column was never set (legacy row) → no day restriction.
    # Empty string means the user explicitly cleared all days → skip.
    # Non-empty applies the day filter.
    email_days_raw = (settings or {}).get("email_days")
    if not force and email_days_raw is not None:
        email_days = email_days_raw.strip()
        if not email_days or _today_code(tz) not in email_days.split(","):
            return

    summary = orchestrator.run_once(conn, sources, user_id=user_id)

    resend = bool(settings and settings["resend_jobs"])
    jobs_to_send = list(summary.found_jobs if resend else summary.new_jobs)
    job_label = "job" if resend else "new job"

    # Rescue jobs saved in a prior run but never emailed because the process
    # crashed between save_jobs committing and mark_emailed running.
    current_keys = {j.key for j in jobs_to_send}
    for rescued in db.get_unemailed_jobs(conn, user_id=user_id):
        if rescued.key not in current_keys:
            jobs_to_send.append(rescued)
            current_keys.add(rescued.key)

    duplicate_keys = {
        row["key"] for row in db.list_jobs(conn, limit=10_000, duplicates="only", user_id=user_id)
    }
    jobs_to_send = [j for j in jobs_to_send if j.key not in duplicate_keys]

    secondary_source_ids = {s.id for s in sources if s.secondary}
    statuses = db.get_job_statuses(conn, user_id, [j.key for j in jobs_to_send])

    exclude_statuses = {
        s for s in ((settings or {}).get("digest_exclude_statuses") or "").split(",") if s
    }
    if exclude_statuses:
        jobs_to_send = [j for j in jobs_to_send if statuses.get(j.key) not in exclude_statuses]

    public_base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    jobs_url = f"{public_base_url}/jobs" if public_base_url else None

    # When resend is on, the email includes both new and re-seen jobs; split them
    # into "Newly identified" / "Already identified" sections per company.
    emailed_keys = db.get_emailed_keys(conn, user_id, [j.key for j in jobs_to_send]) if resend else None

    # Opt-in weekly check-in (#226): only on Sunday, and only if the user
    # turned it on. Every other day stays silent on a clean run exactly as
    # before -- this never fires when there's an actual digest to send.
    force_checkin = _today_code(tz) == "sun" and bool(settings and settings.get("send_weekly_checkin"))

    d = digest.build_digest(
        jobs_to_send, summary.failed_sources, job_label,
        statuses=statuses, searched_at=datetime.now(UTC), jobs_url=jobs_url,
        secondary_source_ids=secondary_source_ids,
        emailed_keys=emailed_keys,
        max_per_company=(settings or {}).get("digest_max_per_company", 0),
        force_checkin=force_checkin,
        source_count=len(sources),
    )
    if d is None:
        return

    if settings is None:
        logger.warning("Skipping digest email for run %s: no settings configured", summary.run_id)
        return

    email_to = [addr.strip() for addr in (settings["email_to"] or "").split(",") if addr.strip()]
    if not email_to:
        logger.warning("Skipping digest email for run %s: no recipients configured", summary.run_id)
        return

    # A member's digest reaches only their own and confirmed addresses (#335).
    owner = db.get_user_by_id(conn, user_id)
    if owner is not None:
        allowed = digest_recipients.deliverable(conn, owner, email_to)
        if len(allowed) < len(email_to):
            logger.info(
                "Run %s: %d unconfirmed digest recipient(s) skipped", summary.run_id,
                len(email_to) - len(allowed),
            )
        email_to = allowed
    if not email_to:
        logger.warning("Skipping digest email for run %s: no confirmed recipients", summary.run_id)
        return

    smtp = db.get_admin_smtp_settings(conn)
    if not smtp or not smtp.get("smtp_host"):
        logger.warning("Skipping digest email for run %s: SMTP host not configured — set it at /settings/email", summary.run_id)
        return

    try:
        emailer.send_email(
            smtp["smtp_host"], smtp["smtp_port"], smtp["smtp_user"],
            os.environ.get("SMTP_PASSWORD", ""), smtp["email_from"], email_to,
            d.subject, d.html_body,
        )
        db.mark_emailed(conn, user_id, [j.key for j in jobs_to_send])
    except Exception:
        logger.exception("Failed to send digest email for run %s", summary.run_id)


def _record_empty_run(conn, user_id: str | None = None) -> None:
    """Record a run row when there is nothing to scrape, so the dashboard
    still shows the scheduler fired."""
    run_id = db.start_run(conn, user_id=user_id)
    db.finish_run(conn, run_id, 0, [])


def _reconcile_users_with_no_sources(conn, sources_by_user: dict) -> None:
    """A user whose last source was deleted has no entry in sources_by_user,
    so the per-user loop below never reconciles their jobs -- without this,
    their already-scraped jobs would stay "active" forever once they have
    zero sources. Mirrors the reconcile_jobs(user_id, set(), set(), []) call
    orchestrator.run_once used to make for every user (including one with no
    sources) before the run_once -> _record_empty_run swap for the
    no-sources-at-all case.

    sources_by_user is a snapshot taken before this loop runs. A member's
    "Run now" can run concurrently with the scheduled loop (BackgroundTasks
    thread), so a user who adds a source after that snapshot but before we
    get here would otherwise have their fresh job(s) marked removed. Take
    orchestrator._run_lock (the same lock a run holds while saving jobs) and
    re-check db.list_sources for each candidate right before reconciling, so
    a source added mid-loop is seen and that user is skipped.
    """
    for user_id in db.list_users_with_active_jobs(conn):
        if user_id in sources_by_user:
            continue
        try:
            with orchestrator._run_lock:
                if db.list_sources(conn, user_id):
                    continue
                db.reconcile_jobs(conn, user_id, set(), set(), [])
        except Exception:
            logger.exception("Failed reconcile for user %s", user_id)


def run_and_notify(pool: ConnectionPool, tz: str = "UTC", force: bool = False,
                    only_user_id: str | None = None) -> None:
    """Run every user's sources (the scheduled cron job), or -- when
    `only_user_id` is given -- just that one user's (a member's "Run now").

    The `only_user_id` path never runs or reconciles any other user: a
    member mashing "Run now" must not be able to trigger scans for other
    tenants or touch their reconcile state (M3).
    """
    with pool.connection() as conn:
        sources_by_user = db.list_all_sources_by_user(conn)
        if only_user_id is not None:
            sources = sources_by_user.get(only_user_id)
            if not sources:
                _record_empty_run(conn, only_user_id)
                try:
                    # Re-check under _run_lock: sources_by_user is a snapshot,
                    # and a concurrent Run now / source add for this same user
                    # could have added a source since it was taken.
                    with orchestrator._run_lock:
                        if not db.list_sources(conn, only_user_id):
                            db.reconcile_jobs(conn, only_user_id, set(), set(), [])
                except Exception:
                    logger.exception("Failed reconcile for user %s", only_user_id)
                return
            try:
                _run_user(conn, only_user_id, sources, tz, force)
            except Exception:
                logger.exception("Failed run for user %s", only_user_id)
            return
        if not sources_by_user:
            _record_empty_run(conn)
            _reconcile_users_with_no_sources(conn, sources_by_user)
            return
        for user_id, sources in sources_by_user.items():
            try:
                _run_user(conn, user_id, sources, tz, force)
            except Exception:
                logger.exception("Failed run for user %s", user_id)
        _reconcile_users_with_no_sources(conn, sources_by_user)


def create_scheduler(pool: ConnectionPool, run_cron: str, tz: str) -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone=tz)
    trigger = CronTrigger.from_crontab(run_cron, timezone=_resolve_tz(tz))
    sched.add_job(run_and_notify, trigger, args=[pool, tz], id="daily_run",
                  misfire_grace_time=3600)
    sched.start()
    return sched


def catch_up_missed_run(pool: ConnectionPool, run_cron: str, tz: str,
                        now: datetime | None = None) -> bool:
    """Start a background run if today's scheduled run was missed.

    misfire_grace_time covers short outages; this covers a restart that
    happens more than an hour after the cron hour. Returns True if a
    catch-up run was started.
    """
    now_local = now or datetime.now(_resolve_tz(tz))
    with pool.connection() as conn:
        last_run = db.get_last_run_date(conn, tz)
    try:
        sched_hour: int | None = int(run_cron.split()[1])
    except (IndexError, ValueError):
        # Non-literal hour field ("*/6", "8,20"): only the date check applies.
        sched_hour = None
    if last_run is not None and last_run >= now_local.date():
        return False
    if sched_hour is not None and now_local.hour < sched_hour:
        return False
    logger.info("Missed daily run detected — triggering catch-up run at startup")
    threading.Thread(
        target=run_and_notify, args=[pool, tz], daemon=True, name="catchup-run",
    ).start()
    return True
