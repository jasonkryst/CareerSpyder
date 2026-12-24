import json
import secrets
import uuid
from datetime import UTC, date, datetime

import psycopg
from psycopg_pool import ConnectionPool

from app.models import FailedSource, Job


def _now() -> str:
    return datetime.now(UTC).isoformat()


def init_db(dsn: str) -> ConnectionPool:
    return ConnectionPool(dsn, min_size=1, max_size=10, open=True)


def get_new_jobs(conn: psycopg.Connection, user_id: str, jobs: list[Job]) -> list[Job]:
    if not jobs:
        return []
    keys = [j.key for j in jobs]
    rows = conn.execute(
        "SELECT key FROM jobs WHERE user_id = %s AND key = ANY(%s)", [user_id, keys],
    ).fetchall()
    known = {r[0] for r in rows}
    return [j for j in jobs if j.key not in known]


def save_jobs(conn: psycopg.Connection, jobs: list[Job], run_id: int, *, user_id: str) -> None:
    if not jobs:
        return
    now = _now()
    locations = {j.location for j in jobs if j.location}
    with conn.cursor() as cur:
        if locations:
            cur.executemany(
                "INSERT INTO geocoded_locations (location, status) VALUES (%s, 'pending') ON CONFLICT DO NOTHING",
                [(loc,) for loc in locations],
            )
        cur.executemany(
            "INSERT INTO jobs "
            "(key, title, company, location, url, posted_date, source_name, source_id, summary, "
            "first_seen_run_id, first_seen_at, user_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (user_id, key) DO NOTHING",
            [
                (j.key, j.title, j.company, j.location, j.url, j.posted_date, j.source_name,
                 j.source_id, j.summary, run_id, now, user_id)
                for j in jobs
            ],
        )
    conn.commit()


def refresh_job_urls(conn: psycopg.Connection, user_id: str, jobs: list[Job]) -> int:
    """Overwrite the stored URL of already-known jobs whose freshly scraped URL
    differs. Job keys never include the URL, so without this an adapter URL fix
    (e.g. issue #175) would leave existing rows pointing at the old, broken link.
    Returns the number of rows updated."""
    if not jobs:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE jobs SET url = %s WHERE user_id = %s AND key = %s AND url IS DISTINCT FROM %s",
            [(j.url, user_id, j.key, j.url) for j in jobs],
        )
        updated = cur.rowcount
    conn.commit()
    return max(updated, 0)


def clear_jobs(conn: psycopg.Connection, user_id: str) -> None:
    conn.execute("DELETE FROM jobs WHERE user_id = %s", (user_id,))
    conn.execute("DELETE FROM job_status_history WHERE user_id = %s", (user_id,))
    conn.commit()


def start_run(conn: psycopg.Connection, kind: str = "scrape", user_id: str | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO runs (started_at, kind, user_id) VALUES (%s, %s, %s) RETURNING id",
        (_now(), kind, user_id),
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError("INSERT INTO runs did not produce an id")
    conn.commit()
    return row[0]


def finish_run(
    conn: psycopg.Connection, run_id: int, new_job_count: int,
    failed_sources: list[FailedSource], *, source_count: int = 0,
) -> None:
    serialized = json.dumps(
        [{"name": fs.name, "url": fs.url, "source_id": fs.source_id} for fs in failed_sources]
    )
    conn.execute(
        "UPDATE runs SET finished_at = %s, new_job_count = %s, failed_sources = %s, "
        "source_count = %s WHERE id = %s",
        (_now(), new_job_count, serialized, source_count, run_id),
    )
    conn.commit()


def get_last_run_date(conn: psycopg.Connection, tz: str = "UTC") -> date | None:
    from zoneinfo import ZoneInfo

    row = conn.execute(
        "SELECT MAX(finished_at) FROM runs WHERE kind = 'scrape' AND finished_at IS NOT NULL"
    ).fetchone()
    if row is None or row[0] is None:
        return None
    local_tz = UTC if tz == "UTC" else ZoneInfo(tz)
    finished = datetime.fromisoformat(row[0]) if isinstance(row[0], str) else row[0]
    return finished.astimezone(local_tz).date()


def _deserialize_failed_sources(raw: str) -> list[dict]:
    entries = json.loads(raw)
    result = []
    for entry in entries:
        if isinstance(entry, str):
            result.append({"name": entry, "url": None, "source_id": None})
        else:
            result.append({
                "name": entry["name"],
                "url": entry.get("url"),
                "source_id": entry.get("source_id"),
            })
    return result


_RUN_SORT_COLUMNS = {
    "started_at": "runs.started_at",
    "finished_at": "runs.finished_at",
    "new_job_count": "runs.new_job_count",
}


def _run_where_sql(failures: str | None, user_id: str | None) -> tuple[str, list]:
    conditions: list[str] = []
    params: list = []
    if failures == "only":
        conditions.append("failed_sources != '[]'")
    elif failures == "clean":
        conditions.append("failed_sources = '[]'")
    if user_id is not None:
        conditions.append("runs.user_id = %s")
        params.append(user_id)
    return ("WHERE " + " AND ".join(conditions) if conditions else ""), params


def list_runs(
    conn: psycopg.Connection, limit: int = 50, offset: int = 0, *,
    sort: str = "", direction: str = "", failures: str | None = None,
    user_id: str | None = None,
) -> list[dict]:
    order_column = _RUN_SORT_COLUMNS.get(sort, "runs.id")
    order_dir = "ASC" if direction == "asc" else "DESC"
    where_sql, params = _run_where_sql(failures, user_id)
    query = (
        "SELECT runs.id, runs.started_at, runs.finished_at, runs.new_job_count, "
        "runs.failed_sources, runs.kind, users.username, runs.source_count "
        "FROM runs LEFT JOIN users ON runs.user_id = users.id "
        f"{where_sql} ORDER BY {order_column} {order_dir}, runs.id {order_dir} "
        "LIMIT %s OFFSET %s"
    )
    rows = conn.execute(query, [*params, limit, offset]).fetchall()
    return [
        {
            "id": r[0], "started_at": r[1], "finished_at": r[2],
            "new_job_count": r[3], "failed_sources": _deserialize_failed_sources(r[4]),
            "kind": r[5], "username": r[6], "source_count": r[7],
        }
        for r in rows
    ]


def count_runs(conn: psycopg.Connection, *, failures: str | None = None, user_id: str | None = None) -> int:
    where_sql, params = _run_where_sql(failures, user_id)
    row = conn.execute(f"SELECT COUNT(*) FROM runs {where_sql}", params).fetchone()
    return row[0] if row else 0


def get_settings(conn: psycopg.Connection, user_id: str) -> dict | None:
    row = conn.execute(
        "SELECT smtp_host, smtp_port, smtp_user, email_from, email_to, email_days, resend_jobs, "
        "hide_not_interested_on_map, digest_max_per_company, digest_exclude_statuses, "
        "send_weekly_checkin "
        "FROM settings WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "smtp_host": row[0], "smtp_port": row[1], "smtp_user": row[2],
        "email_from": row[3], "email_to": row[4],
        "email_days": row[5], "resend_jobs": row[6],
        "hide_not_interested_on_map": row[7],
        "digest_max_per_company": row[8] or 0,
        "digest_exclude_statuses": row[9] or "",
        "send_weekly_checkin": row[10],
    }


def get_admin_smtp_settings(conn: psycopg.Connection) -> dict | None:
    row = conn.execute(
        "SELECT s.smtp_host, s.smtp_port, s.smtp_user, s.email_from "
        "FROM settings s JOIN users u ON s.user_id = u.id "
        "WHERE u.role = 'admin' LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    return {"smtp_host": row[0], "smtp_port": row[1], "smtp_user": row[2], "email_from": row[3]}


def save_settings(conn: psycopg.Connection, user_id: str, smtp_host: str, smtp_port: int,
                   smtp_user: str, email_from: str) -> None:
    conn.execute(
        "INSERT INTO settings (user_id, smtp_host, smtp_port, smtp_user, email_from) "
        "VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT(user_id) DO UPDATE SET "
        "smtp_host=excluded.smtp_host, smtp_port=excluded.smtp_port, "
        "smtp_user=excluded.smtp_user, email_from=excluded.email_from",
        (user_id, smtp_host, smtp_port, smtp_user, email_from),
    )
    conn.commit()


def save_preferences(
    conn: psycopg.Connection, user_id: str, email_days: str, resend_jobs: bool, email_to: str,
    hide_not_interested_on_map: bool = True,
    digest_max_per_company: int = 0,
    digest_exclude_statuses: str = "",
    send_weekly_checkin: bool = False,
) -> None:
    conn.execute(
        "INSERT INTO settings "
        "(user_id, email_days, resend_jobs, email_to, hide_not_interested_on_map, "
        "digest_max_per_company, digest_exclude_statuses, send_weekly_checkin) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT(user_id) DO UPDATE SET "
        "email_days=excluded.email_days, resend_jobs=excluded.resend_jobs, "
        "email_to=excluded.email_to, "
        "hide_not_interested_on_map=excluded.hide_not_interested_on_map, "
        "digest_max_per_company=excluded.digest_max_per_company, "
        "digest_exclude_statuses=excluded.digest_exclude_statuses, "
        "send_weekly_checkin=excluded.send_weekly_checkin",
        (user_id, email_days, resend_jobs, email_to, hide_not_interested_on_map,
         digest_max_per_company, digest_exclude_statuses, send_weekly_checkin),
    )
    conn.commit()


def _seed_settings(conn: psycopg.Connection, user_id: str, smtp_host: str, smtp_port: int,
                   smtp_user: str, email_from: str, email_to: str) -> None:
    # SMTP fields always sync from env vars so adding/changing them in Portainer takes effect
    # on the next restart without requiring a settings-page visit.  Preference columns
    # (email_to, email_days, resend_jobs, …) are untouched on conflict — they belong to the user.
    conn.execute(
        "INSERT INTO settings (user_id, smtp_host, smtp_port, smtp_user, email_from, email_to, email_days) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'mon,tue,wed,thu,fri,sat,sun') "
        "ON CONFLICT (user_id) DO UPDATE SET "
        "smtp_host = EXCLUDED.smtp_host, smtp_port = EXCLUDED.smtp_port, "
        "smtp_user = EXCLUDED.smtp_user, email_from = EXCLUDED.email_from",
        (user_id, smtp_host, smtp_port, smtp_user, email_from, email_to),
    )
    conn.commit()


_JOB_SORT_COLUMNS = {
    "company": "LOWER(jobs.company)",
    "title": "LOWER(jobs.title)",
    "first_seen_at": "jobs.first_seen_at",
    "age_days": (
        "(EXTRACT(EPOCH FROM ("
        "COALESCE(jobs.removed_at::timestamptz, NOW()) - jobs.first_seen_at::timestamptz"
        ")) / 86400)"
    ),
}


def _job_filters_sql(
    company: str | None, source_name: list[str] | None, removed: str | None, emailed: str | None,
    status: list[str] | None = None, location: str | None = None, duplicates: str | None = None,
    state: list[str] | None = None,
    zip_lat: float | None = None, zip_lng: float | None = None, radius_miles: float | None = None,
    user_id: str | None = None,
    search: str | None = None,
) -> tuple[str, list]:
    clauses = []
    params: list = []
    if company:
        clauses.append("jobs.company ILIKE %s")
        params.append(f"%{company}%")
    if search:
        clauses.append("(jobs.title ILIKE %s OR jobs.company ILIKE %s)")
        params.append(f"%{search}%")
        params.append(f"%{search}%")
    if source_name:
        ph = ",".join(["%s"] * len(source_name))
        clauses.append(f"jobs.source_name IN ({ph})")
        params.extend(source_name)
    if removed == "active":
        clauses.append("jobs.removed_at IS NULL")
    elif removed == "removed":
        clauses.append("jobs.removed_at IS NOT NULL")
    if emailed == "sent":
        clauses.append("jobs.emailed_at IS NOT NULL")
    elif emailed == "not_sent":
        clauses.append("jobs.emailed_at IS NULL")
    if status:
        none_selected = "none" in status
        real = [s for s in status if s != "none"]
        if none_selected and real:
            ph = ",".join(["%s"] * len(real))
            clauses.append(f"(jobs.status IS NULL OR jobs.status IN ({ph}))")
            params.extend(real)
        elif none_selected:
            clauses.append("jobs.status IS NULL")
        else:
            ph = ",".join(["%s"] * len(real))
            clauses.append(f"jobs.status IN ({ph})")
            params.extend(real)
    if location == "__unresolved__":
        clauses.append("(geocoded_locations.status IS NULL OR geocoded_locations.status != 'resolved')")
    elif location:
        clauses.append("geocoded_locations.display_name = %s")
        params.append(location)
    if duplicates == "only":
        clauses.append("jobs.is_duplicate = TRUE")
    elif duplicates != "include":
        clauses.append("jobs.is_duplicate = FALSE")
    if state:
        ph = ",".join(["%s"] * len(state))
        clauses.append(f"geocoded_locations.region IN ({ph})")
        params.extend(state)
    if zip_lat is not None and zip_lng is not None and radius_miles is not None:
        clauses.append("haversine_miles(geocoded_locations.lat, geocoded_locations.lng, %s, %s) <= %s")
        params.extend([zip_lat, zip_lng, radius_miles])
    if user_id is not None:
        clauses.append("jobs.user_id = %s")
        params.append(user_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def list_jobs(
    conn: psycopg.Connection, limit: int = 25, offset: int = 0, *,
    sort: str = "", direction: str = "",
    company: str | None = None, source_name: list[str] | None = None,
    removed: str | None = None, emailed: str | None = None, status: list[str] | None = None,
    location: str | None = None, duplicates: str | None = None,
    state: list[str] | None = None,
    zip_lat: float | None = None, zip_lng: float | None = None, radius_miles: float | None = None,
    user_id: str | None = None,
    search: str | None = None,
) -> list[dict]:
    order_column = _JOB_SORT_COLUMNS.get(sort, "jobs.first_seen_at")
    order_dir = "ASC" if direction == "asc" else "DESC"
    where_sql, params = _job_filters_sql(
        company, source_name, removed, emailed, status, location, duplicates,
        state=state, zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
        user_id=user_id, search=search,
    )
    query = (
        "SELECT jobs.key, jobs.title, jobs.company, jobs.location, geocoded_locations.display_name, "
        "jobs.location_override, gl_ov.display_name, "
        "jobs.url, jobs.posted_date, jobs.source_name, jobs.source_id, jobs.summary, "
        "jobs.first_seen_at, jobs.removed_at, jobs.emailed_at, jobs.status, "
        "jobs.is_duplicate, jobs.duplicate_of, users.username, jobs.user_id::text, jobs.notes "
        "FROM jobs "
        "LEFT JOIN geocoded_locations ON jobs.location = geocoded_locations.location "
        "LEFT JOIN geocoded_locations gl_ov ON jobs.location_override = gl_ov.location "
        "LEFT JOIN users ON jobs.user_id = users.id "
        f"{where_sql} ORDER BY {order_column} {order_dir}, jobs.key {order_dir} LIMIT %s OFFSET %s"
    )
    rows = conn.execute(query, [*params, limit, offset]).fetchall()
    return [
        {
            "key": r[0], "title": r[1], "company": r[2],
            "location": r[6] or r[5] or r[4] or r[3],
            "base_location": r[4] or r[3],
            "location_override": r[5],
            "is_overridden": r[5] is not None,
            "url": r[7],
            "posted_date": r[8], "source_name": r[9], "source_id": r[10], "summary": r[11],
            "first_seen_at": r[12], "removed_at": r[13], "emailed_at": r[14], "status": r[15],
            "is_duplicate": bool(r[16]), "duplicate_of": r[17], "username": r[18],
            "user_id": r[19], "notes": r[20],
        }
        for r in rows
    ]


def count_jobs(
    conn: psycopg.Connection, *,
    company: str | None = None, source_name: list[str] | None = None,
    removed: str | None = None, emailed: str | None = None, status: list[str] | None = None,
    location: str | None = None, duplicates: str | None = None,
    state: list[str] | None = None,
    zip_lat: float | None = None, zip_lng: float | None = None, radius_miles: float | None = None,
    user_id: str | None = None,
    search: str | None = None,
) -> int:
    where_sql, params = _job_filters_sql(
        company, source_name, removed, emailed, status, location, duplicates,
        state=state, zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
        user_id=user_id, search=search,
    )
    row = conn.execute(
        "SELECT COUNT(*) FROM jobs LEFT JOIN geocoded_locations "
        f"ON jobs.location = geocoded_locations.location {where_sql}",
        params,
    ).fetchone()
    return row[0] if row else 0


def list_job_source_names(conn: psycopg.Connection, user_id: str | None = None) -> list[str]:
    if user_id is not None:
        rows = conn.execute(
            "SELECT source_name FROM (SELECT DISTINCT source_name FROM jobs WHERE user_id = %s) t "
            "ORDER BY LOWER(source_name)",
            (user_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT source_name FROM (SELECT DISTINCT source_name FROM jobs) t "
            "ORDER BY LOWER(source_name)"
        ).fetchall()
    return [r[0] for r in rows]


def list_job_locations(conn: psycopg.Connection, user_id: str | None = None) -> list[str]:
    owner_sql, params = ("AND jobs.user_id = %s", [user_id]) if user_id is not None else ("", [])
    rows = conn.execute(
        "SELECT display_name FROM ("
        "SELECT DISTINCT gl.display_name FROM jobs "
        "JOIN geocoded_locations gl ON gl.location = jobs.location "
        f"WHERE gl.status = 'resolved' AND gl.display_name IS NOT NULL {owner_sql}"
        ") t ORDER BY LOWER(display_name)",
        params,
    ).fetchall()
    return [r[0] for r in rows]


def list_job_states(conn: psycopg.Connection, user_id: str | None = None) -> list[str]:
    owner_sql, params = ("AND jobs.user_id = %s", [user_id]) if user_id is not None else ("", [])
    rows = conn.execute(
        "SELECT region FROM ("
        "SELECT DISTINCT gl.region FROM jobs "
        "JOIN geocoded_locations gl ON gl.location = jobs.location "
        f"WHERE gl.status IN ('resolved', 'manual') AND gl.region IS NOT NULL {owner_sql}"
        ") t ORDER BY LOWER(region)",
        params,
    ).fetchall()
    return [r[0] for r in rows]


def list_mappable_jobs(
    conn: psycopg.Connection, *,
    company: str | None = None, source_name: list[str] | None = None, location: str | None = None,
    removed: str | None = None, emailed: str | None = None, status: list[str] | None = None,
    exclude_status: str | None = None, duplicates: str | None = None,
    state: list[str] | None = None,
    zip_lat: float | None = None, zip_lng: float | None = None, radius_miles: float | None = None,
    user_id: str | None = None, search: str | None = None,
) -> list[dict]:
    where_sql, params = _job_filters_sql(
        company, source_name, removed, emailed, status, location, duplicates,
        state=state, zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
        user_id=user_id, search=search,
    )
    clauses = ["geocoded_locations.status IN ('resolved', 'manual')"]
    if exclude_status:
        clauses.append("(jobs.status IS NULL OR jobs.status != %s)")
        params.append(exclude_status)
    resolved_clause = " AND ".join(clauses)
    where_sql = f"{where_sql} AND {resolved_clause}" if where_sql else f"WHERE {resolved_clause}"
    query = (
        "SELECT jobs.key, jobs.title, jobs.company, jobs.url, jobs.location_override, "
        "geocoded_locations.display_name, geocoded_locations.lat, geocoded_locations.lng "
        "FROM jobs LEFT JOIN geocoded_locations "
        "ON COALESCE(jobs.location_override, jobs.location) = geocoded_locations.location "
        f"{where_sql}"
    )
    rows = conn.execute(query, params).fetchall()
    return [
        {"key": r[0], "title": r[1], "company": r[2], "url": r[3],
         "is_overridden": r[4] is not None,
         "display_name": r[5], "lat": r[6], "lng": r[7]}
        for r in rows
    ]


def mark_emailed(conn: psycopg.Connection, user_id: str, keys: list[str]) -> None:
    if not keys:
        return
    now = _now()
    placeholders = ",".join(["%s"] * len(keys))
    conn.execute(
        f"UPDATE jobs SET emailed_at = %s WHERE user_id = %s AND key IN ({placeholders})",
        [now, user_id, *keys],
    )
    conn.commit()


def get_unemailed_jobs(conn: psycopg.Connection, user_id: str | None = None) -> list[Job]:
    """Return Job objects for active jobs that have never been included in a digest email.

    Used to rescue jobs dropped by a crash between save_jobs committing and
    mark_emailed running.  Only active (removed_at IS NULL) rows are returned so
    we don't re-surface jobs that were posted, missed, and then taken down.
    Pass user_id to restrict to one user's jobs; None returns across all users.
    """
    if user_id is not None:
        rows = conn.execute(
            "SELECT key, title, company, location, url, posted_date, source_name, source_id, summary "
            "FROM jobs WHERE emailed_at IS NULL AND removed_at IS NULL AND user_id = %s",
            (user_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT key, title, company, location, url, posted_date, source_name, source_id, summary "
            "FROM jobs WHERE emailed_at IS NULL AND removed_at IS NULL"
        ).fetchall()
    return [
        Job(key=r[0], title=r[1], company=r[2], location=r[3], url=r[4],
            posted_date=r[5], source_name=r[6] or "", source_id=r[7], summary=r[8])
        for r in rows
    ]


def reconcile_jobs(conn: psycopg.Connection, user_id: str, configured_source_ids: set[str],
                    succeeded_source_ids: set[str], found_jobs: list[Job]) -> None:
    found_keys = {j.key for j in found_jobs}
    now = _now()

    active_rows = conn.execute(
        "SELECT key, source_id FROM jobs "
        "WHERE user_id = %s AND removed_at IS NULL AND source_id IS NOT NULL",
        (user_id,),
    ).fetchall()
    deleted_source_ids = {sid for _, sid in active_rows if sid not in configured_source_ids}

    remove_keys = [
        key for key, sid in active_rows
        if (sid in succeeded_source_ids and key not in found_keys) or sid in deleted_source_ids
    ]
    if remove_keys:
        placeholders = ",".join(["%s"] * len(remove_keys))
        conn.execute(
            f"UPDATE jobs SET removed_at = %s WHERE user_id = %s AND key IN ({placeholders})",
            [now, user_id, *remove_keys],
        )

    removed_rows = conn.execute(
        "SELECT key FROM jobs WHERE user_id = %s AND removed_at IS NOT NULL", (user_id,),
    ).fetchall()
    reactivate_keys = [key for (key,) in removed_rows if key in found_keys]
    if reactivate_keys:
        placeholders = ",".join(["%s"] * len(reactivate_keys))
        # Reset emailed_at so reactivated jobs are picked up by the next digest run.
        conn.execute(
            f"UPDATE jobs SET removed_at = NULL, emailed_at = NULL "
            f"WHERE user_id = %s AND key IN ({placeholders})",
            [user_id, *reactivate_keys],
        )

    conn.commit()


def mark_job_removed(conn: psycopg.Connection, user_id: str, key: str) -> None:
    exists = conn.execute(
        "SELECT 1 FROM jobs WHERE user_id = %s AND key = %s", (user_id, key),
    ).fetchone()
    if exists is None:
        raise KeyError(key)
    conn.execute(
        "UPDATE jobs SET removed_at = %s WHERE user_id = %s AND key = %s AND removed_at IS NULL",
        (_now(), user_id, key),
    )
    conn.commit()


def set_job_status(conn: psycopg.Connection, user_id: str, key: str, status: str | None) -> None:
    now = _now()
    cur = conn.execute(
        "UPDATE jobs SET status = %s WHERE user_id = %s AND key = %s", (status, user_id, key),
    )
    if cur.rowcount == 0:
        raise KeyError(key)
    conn.execute(
        "INSERT INTO job_status_history (user_id, job_key, status, changed_at) VALUES (%s, %s, %s, %s)",
        (user_id, key, status, now),
    )
    conn.commit()


def bulk_set_status(conn: psycopg.Connection, user_id: str, keys: list[str], status: str | None) -> int:
    """Set `status` on every key in `keys` owned by `user_id`; keys owned by
    another user (or not found) are silently excluded, not errored -- bulk
    updates are scoped via this WHERE clause rather than trusting the caller
    to only submit keys it owns. Returns the number of rows actually updated."""
    if not keys:
        return 0
    now = _now()
    cur = conn.execute(
        "UPDATE jobs SET status = %s WHERE user_id = %s AND key = ANY(%s) RETURNING key",
        (status, user_id, keys),
    )
    updated_keys = [row[0] for row in cur.fetchall()]
    if updated_keys:
        with conn.cursor() as c:
            c.executemany(
                "INSERT INTO job_status_history (user_id, job_key, status, changed_at) VALUES (%s, %s, %s, %s)",
                [(user_id, key, status, now) for key in updated_keys],
            )
    conn.commit()
    return len(updated_keys)


def get_geocoded_location(conn: psycopg.Connection, location: str) -> dict | None:
    row = conn.execute(
        "SELECT display_name, city, region, country, lat, lng, provider FROM geocoded_locations "
        "WHERE location = %s AND status IN ('resolved', 'manual')",
        (location,),
    ).fetchone()
    if row is None:
        return None
    return {
        "display_name": row[0], "city": row[1], "region": row[2],
        "country": row[3], "lat": row[4], "lng": row[5], "provider": row[6],
    }


def set_location_override(
    conn: psycopg.Connection, user_id: str, key: str, location: str,
    display_name: str, city: str | None, region: str | None, country: str | None,
    lat: float, lng: float, provider: str,
) -> None:
    now = _now()
    cur = conn.execute(
        "SELECT key FROM jobs WHERE user_id = %s AND key = %s", (user_id, key),
    ).fetchone()
    if cur is None:
        raise KeyError(key)
    conn.execute(
        "INSERT INTO geocoded_locations "
        "(location, display_name, city, region, country, lat, lng, status, provider, resolved_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'manual', %s, %s) "
        "ON CONFLICT(location) DO UPDATE SET "
        "display_name=excluded.display_name, city=excluded.city, region=excluded.region, "
        "country=excluded.country, lat=excluded.lat, lng=excluded.lng, "
        "status='manual', provider=excluded.provider, resolved_at=excluded.resolved_at",
        (location, display_name, city, region, country, lat, lng, provider, now),
    )
    conn.execute(
        "UPDATE jobs SET location_override = %s WHERE user_id = %s AND key = %s",
        (location, user_id, key),
    )
    conn.commit()


def clear_location_override(conn: psycopg.Connection, user_id: str, key: str) -> None:
    cur = conn.execute(
        "UPDATE jobs SET location_override = NULL WHERE user_id = %s AND key = %s", (user_id, key),
    )
    if cur.rowcount == 0:
        raise KeyError(key)
    conn.commit()


def get_job_statuses(conn: psycopg.Connection, user_id: str, keys: list[str]) -> dict[str, str | None]:
    if not keys:
        return {}
    placeholders = ",".join(["%s"] * len(keys))
    rows = conn.execute(
        f"SELECT key, status FROM jobs WHERE user_id = %s AND key IN ({placeholders})",
        [user_id, *keys],
    ).fetchall()
    return {key: status for key, status in rows}


def get_emailed_keys(conn: psycopg.Connection, user_id: str, keys: list[str]) -> set[str]:
    """Return the subset of `keys` that have been included in a prior digest email."""
    if not keys:
        return set()
    placeholders = ",".join(["%s"] * len(keys))
    rows = conn.execute(
        f"SELECT key FROM jobs WHERE user_id = %s AND key IN ({placeholders}) "
        f"AND emailed_at IS NOT NULL",
        [user_id, *keys],
    ).fetchall()
    return {r[0] for r in rows}


def set_job_duplicate(conn: psycopg.Connection, user_id: str, key: str,
                      duplicate_of: str | None = None) -> None:
    cur = conn.execute(
        "UPDATE jobs SET is_duplicate = TRUE, duplicate_of = %s WHERE user_id = %s AND key = %s",
        (duplicate_of, user_id, key),
    )
    if cur.rowcount == 0:
        raise KeyError(key)
    conn.commit()


def clear_job_duplicate(conn: psycopg.Connection, user_id: str, key: str) -> None:
    cur = conn.execute(
        "UPDATE jobs SET is_duplicate = FALSE, duplicate_of = NULL WHERE user_id = %s AND key = %s",
        (user_id, key),
    )
    if cur.rowcount == 0:
        raise KeyError(key)
    conn.commit()


def set_job_notes(conn: psycopg.Connection, user_id: str, key: str, notes: str) -> None:
    cur = conn.execute(
        "UPDATE jobs SET notes = %s WHERE user_id = %s AND key = %s", (notes, user_id, key),
    )
    if cur.rowcount == 0:
        raise KeyError(key)
    conn.commit()


def get_job_status_history(
    conn: psycopg.Connection, owned_keys: list[tuple[str, str]],
) -> dict[tuple[str, str], list[dict]]:
    """History for (user_id, key) pairs -- the same key can belong to several users."""
    if not owned_keys:
        return {}
    placeholders = ",".join(["(%s::uuid, %s)"] * len(owned_keys))
    params = [value for pair in owned_keys for value in pair]
    rows = conn.execute(
        f"SELECT user_id::text, job_key, status, changed_at FROM job_status_history "
        f"WHERE (user_id, job_key) IN ({placeholders}) ORDER BY changed_at DESC, id DESC",
        params,
    ).fetchall()
    history: dict[tuple[str, str], list[dict]] = {}
    for user_id, job_key, status, changed_at in rows:
        history.setdefault((user_id, job_key), []).append({"status": status, "changed_at": changed_at})
    return history


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

def normalize_email(email: str) -> str:
    """Trim and lowercase an email address: the stored and the compared form
    (#291). Phone keyboards capitalize the first letter, and people type the
    same address in different cases."""
    return email.strip().lower()


def create_user(
    conn: psycopg.Connection, username: str, email: str,
    password_hash: str, role: str = "member",
) -> dict:
    username = username.strip()
    email = normalize_email(email)
    row = conn.execute(
        "INSERT INTO users (username, email, password_hash, role) "
        "VALUES (%s, %s, %s, %s) RETURNING id, username, email, role, is_active, created_at",
        (username, email, password_hash, role),
    ).fetchone()
    if row is None:
        raise RuntimeError("INSERT INTO users did not produce a row")
    conn.commit()
    return {"id": str(row[0]), "username": row[1], "email": row[2],
            "role": row[3], "is_active": row[4], "created_at": str(row[5])}


def get_user_by_id(conn: psycopg.Connection, user_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, username, email, role, is_active, created_at FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "username": row[1], "email": row[2],
            "role": row[3], "is_active": row[4], "created_at": str(row[5])}


def get_user_by_id_with_hash(conn: psycopg.Connection, user_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, username, email, password_hash, role, is_active, created_at "
        "FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": str(row[0]), "username": row[1], "email": row[2],
        "password_hash": row[3], "role": row[4], "is_active": row[5],
        "created_at": str(row[6]),
    }


def update_password(conn: psycopg.Connection, user_id: str, new_hash: str) -> None:
    """Set a new password hash and revoke every session of that user (#326);
    a caller that keeps the user signed in starts a fresh session after."""
    conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (new_hash, user_id))
    conn.execute("DELETE FROM user_sessions WHERE user_id = %s", (user_id,))
    conn.commit()


def get_user_by_username(conn: psycopg.Connection, username: str) -> dict | None:
    """Case- and whitespace-insensitive lookup (#291). Usernames keep their
    display case. Rows created before #291 can differ only by case, so the
    exact-case row wins, then the oldest."""
    username = username.strip()
    row = conn.execute(
        "SELECT id, username, email, password_hash, role, is_active FROM users "
        "WHERE lower(username) = lower(%s) "
        "ORDER BY (username = %s) DESC, created_at LIMIT 1",
        (username, username),
    ).fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "username": row[1], "email": row[2],
            "password_hash": row[3], "role": row[4], "is_active": row[5]}


def get_user_by_email(conn: psycopg.Connection, email: str) -> dict | None:
    row = conn.execute(
        "SELECT id, username, email, role, is_active FROM users "
        "WHERE lower(btrim(email)) = %s ORDER BY created_at LIMIT 1",
        (normalize_email(email),),
    ).fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "username": row[1], "email": row[2],
            "role": row[3], "is_active": row[4]}


def list_users(conn: psycopg.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT u.id, u.username, u.email, u.role, u.is_active, u.created_at, "
        "(SELECT COUNT(*) FROM sources WHERE sources.user_id = u.id) AS source_count, "
        "(SELECT COUNT(*) FROM jobs WHERE jobs.user_id = u.id AND jobs.removed_at IS NULL) "
        "AS active_job_count "
        "FROM users u ORDER BY u.created_at"
    ).fetchall()
    return [{"id": str(r[0]), "username": r[1], "email": r[2],
             "role": r[3], "is_active": r[4], "created_at": str(r[5]),
             "source_count": r[6], "active_job_count": r[7]} for r in rows]


def deactivate_user(conn: psycopg.Connection, user_id: str) -> None:
    conn.execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user_id,))
    conn.execute("DELETE FROM user_sessions WHERE user_id = %s", (user_id,))
    conn.commit()


# ---------------------------------------------------------------------------
# Sessions (#326) -- every query is scoped by user_id
# ---------------------------------------------------------------------------

# Sessions older than this are pruned when the same user signs in again.
_SESSION_PRUNE_AFTER = "30 days"
# last_seen_at is refreshed at most this often, so a busy page doesn't write
# on every request.
_SESSION_TOUCH_EVERY = "5 minutes"


def create_session(conn: psycopg.Connection, user_id: str) -> str:
    """Record a new session for `user_id` and return its random id."""
    session_id = secrets.token_urlsafe(32)
    conn.execute(
        "DELETE FROM user_sessions WHERE user_id = %s AND created_at < NOW() - %s::interval",
        (user_id, _SESSION_PRUNE_AFTER),
    )
    conn.execute("INSERT INTO user_sessions (id, user_id) VALUES (%s, %s)", (session_id, user_id))
    conn.commit()
    return session_id


def session_is_valid(
    conn: psycopg.Connection, user_id: str, session_id: str, *, max_age_s: int, idle_s: int,
) -> bool:
    """True if `session_id` is a live session of `user_id`: not revoked, no
    older than `max_age_s`, and -- when `idle_s` > 0 -- used within the last
    `idle_s` seconds. Refreshes last_seen_at when it's stale."""
    row = conn.execute(
        "SELECT created_at > NOW() - make_interval(secs => %s), "
        "       (%s = 0 OR last_seen_at > NOW() - make_interval(secs => %s)), "
        "       last_seen_at < NOW() - %s::interval "
        "FROM user_sessions WHERE id = %s AND user_id = %s",
        (max_age_s, idle_s, idle_s, _SESSION_TOUCH_EVERY, session_id, user_id),
    ).fetchone()
    if row is None:
        return False
    fresh, active, stale_touch = row
    if not (fresh and active):
        return False
    if stale_touch:
        conn.execute(
            "UPDATE user_sessions SET last_seen_at = NOW() WHERE id = %s AND user_id = %s",
            (session_id, user_id),
        )
        conn.commit()
    return True


def delete_session(conn: psycopg.Connection, user_id: str, session_id: str) -> None:
    conn.execute("DELETE FROM user_sessions WHERE id = %s AND user_id = %s", (session_id, user_id))
    conn.commit()


def delete_user_sessions(
    conn: psycopg.Connection, user_id: str, *, except_session_id: str | None = None,
) -> int:
    """Revoke all of `user_id`'s sessions, optionally keeping one. Returns
    how many were removed."""
    cur = conn.execute(
        "DELETE FROM user_sessions WHERE user_id = %s AND id IS DISTINCT FROM %s",
        (user_id, except_session_id),
    )
    conn.commit()
    return cur.rowcount


def count_user_sessions(conn: psycopg.Connection, user_id: str) -> int:
    row = conn.execute("SELECT COUNT(*) FROM user_sessions WHERE user_id = %s", (user_id,)).fetchone()
    return int(row[0]) if row else 0


# ---------------------------------------------------------------------------
# Digest recipients (#335) -- every query is scoped by user_id
# ---------------------------------------------------------------------------

def get_verified_recipients(conn: psycopg.Connection, user_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT email FROM digest_recipients WHERE user_id = %s AND verified_at IS NOT NULL",
        (user_id,),
    ).fetchall()
    return {r[0] for r in rows}


def mark_recipient_verified(conn: psycopg.Connection, user_id: str, email: str) -> None:
    conn.execute(
        "INSERT INTO digest_recipients (user_id, email, verified_at) VALUES (%s, %s, NOW()) "
        "ON CONFLICT (user_id, email) DO UPDATE "
        "SET verified_at = COALESCE(digest_recipients.verified_at, NOW())",
        (user_id, normalize_email(email)),
    )
    conn.commit()


def claim_recipient_confirmation(
    conn: psycopg.Connection, user_id: str, email: str, resend_after: str = "24 hours",
) -> bool:
    """Atomically decide whether to email a confirmation to `email` now: True
    (and stamp last_sent_at) unless it's already verified or one went out
    within `resend_after`."""
    row = conn.execute(
        "INSERT INTO digest_recipients (user_id, email, last_sent_at) VALUES (%s, %s, NOW()) "
        "ON CONFLICT (user_id, email) DO UPDATE SET last_sent_at = NOW() "
        "WHERE digest_recipients.verified_at IS NULL AND ("
        "  digest_recipients.last_sent_at IS NULL "
        "  OR digest_recipients.last_sent_at < NOW() - %s::interval) "
        "RETURNING 1",
        (user_id, normalize_email(email), resend_after),
    ).fetchone()
    conn.commit()
    return row is not None


# ---------------------------------------------------------------------------
# Invite tokens
# ---------------------------------------------------------------------------

def create_invite(
    conn: psycopg.Connection, email: str, created_by: str, expires_in_days: int = 7,
) -> dict:
    from datetime import UTC, datetime, timedelta
    expires_at = datetime.now(UTC) + timedelta(days=expires_in_days)
    email = normalize_email(email)
    row = conn.execute(
        "INSERT INTO invite_tokens (email, created_by, expires_at) "
        "VALUES (%s, %s, %s) "
        "RETURNING token, email, expires_at",
        (email, created_by, expires_at),
    ).fetchone()
    if row is None:
        raise RuntimeError("INSERT INTO invite_tokens did not produce a row")
    conn.commit()
    return {"token": str(row[0]), "email": row[1], "expires_at": str(row[2])}


def get_invite(conn: psycopg.Connection, token: str) -> dict | None:
    try:
        uuid.UUID(token)
    except ValueError:
        # Not a well-formed UUID -- treat as "not found" rather than letting an
        # untrusted, arbitrary token string reach the database as a query param
        # (Postgres would otherwise raise InvalidTextRepresentation).
        return None
    row = conn.execute(
        "SELECT token, email, created_by, expires_at, used_at FROM invite_tokens WHERE token = %s",
        (token,),
    ).fetchone()
    if row is None:
        return None
    return {"token": str(row[0]), "email": row[1], "created_by": str(row[2]),
            "expires_at": str(row[3]), "used_at": str(row[4]) if row[4] else None}


def claim_invite(conn: psycopg.Connection, token: str) -> bool:
    """Atomically mark an invite used. Returns True only for the one request
    that flipped used_at, so concurrent registrations can't share an invite."""
    cur = conn.execute(
        "UPDATE invite_tokens SET used_at = NOW() WHERE token = %s AND used_at IS NULL", (token,),
    )
    conn.commit()
    return cur.rowcount == 1


def release_invite(conn: psycopg.Connection, token: str) -> None:
    """Undo claim_invite after a downstream failure (e.g. create_user losing
    a uniqueness race), so the invite can be retried. A failed statement
    earlier in the transaction leaves the connection aborted -- roll back
    first so this UPDATE can run and the connection ends in a clean state."""
    conn.rollback()
    conn.execute(
        "UPDATE invite_tokens SET used_at = NULL WHERE token = %s", (token,),
    )
    conn.commit()


def list_invites(conn: psycopg.Connection, created_by: str) -> list[dict]:
    """Every invite created by this admin, newest first, with a computed
    `status` of 'pending', 'accepted', or 'expired' (expiry is also how a
    revoked invite is represented -- see revoke_invite)."""
    rows = conn.execute(
        "SELECT token, email, created_at, expires_at, used_at FROM invite_tokens "
        "WHERE created_by = %s ORDER BY created_at DESC",
        (created_by,),
    ).fetchall()
    now = datetime.now(UTC)
    result = []
    for token, email, created_at, expires_at, used_at in rows:
        if used_at is not None:
            status = "accepted"
        elif expires_at is not None and expires_at < now:
            status = "expired"
        else:
            status = "pending"
        result.append({
            "token": str(token), "email": email, "created_at": str(created_at),
            "expires_at": str(expires_at), "used_at": str(used_at) if used_at else None,
            "status": status,
        })
    return result


def revoke_invite(conn: psycopg.Connection, created_by: str, token: str) -> bool:
    """Immediately expire a pending invite owned by created_by so it can no
    longer be used to register. Returns False if the token doesn't exist,
    isn't owned by created_by, or has already been accepted."""
    try:
        uuid.UUID(token)
    except ValueError:
        return False
    cur = conn.execute(
        "UPDATE invite_tokens SET expires_at = NOW() "
        "WHERE token = %s AND created_by = %s AND used_at IS NULL",
        (token, created_by),
    )
    conn.commit()
    return cur.rowcount == 1


def resend_invite(conn: psycopg.Connection, created_by: str, token: str) -> dict | None:
    """Invalidate an existing, not-yet-accepted invite owned by created_by and
    issue a fresh one for the same email. Returns the new invite dict, or
    None if the token doesn't exist, isn't owned by created_by, or has
    already been accepted."""
    try:
        uuid.UUID(token)
    except ValueError:
        return None
    row = conn.execute(
        "SELECT email FROM invite_tokens WHERE token = %s AND created_by = %s AND used_at IS NULL",
        (token, created_by),
    ).fetchone()
    if row is None:
        return None
    conn.execute("UPDATE invite_tokens SET expires_at = NOW() WHERE token = %s", (token,))
    return create_invite(conn, row[0], created_by)


# ---------------------------------------------------------------------------
# Sources (per-user, replaces sources.json)
# ---------------------------------------------------------------------------

def _source_row_to_model(config_data: dict):
    from pydantic import TypeAdapter

    from app.config import SourceConfig  # local import to avoid circular dep
    return TypeAdapter(SourceConfig).validate_python(config_data)


def list_sources(conn: psycopg.Connection, user_id: str) -> list:
    rows = conn.execute(
        "SELECT config FROM sources WHERE user_id = %s ORDER BY name",
        (user_id,),
    ).fetchall()
    return [_source_row_to_model(r[0]) for r in rows]


def list_all_sources_by_user(conn: psycopg.Connection) -> dict[str, list]:
    """Returns {user_id: [SourceConfig, ...]} for every user that has sources."""
    rows = conn.execute(
        "SELECT user_id::text, config FROM sources ORDER BY user_id, name"
    ).fetchall()
    result: dict[str, list] = {}
    for user_id, config_data in rows:
        result.setdefault(user_id, []).append(_source_row_to_model(config_data))
    return result


def list_users_with_active_jobs(conn: psycopg.Connection) -> set[str]:
    """Returns the ids of every user who owns at least one active (not-removed) job.

    Used by the scheduler to still reconcile a user's jobs when they have no
    configured sources left (e.g. their last source was deleted) -- such a
    user has no entry in list_all_sources_by_user's result, but their
    already-scraped jobs still need to be marked removed.
    """
    rows = conn.execute(
        "SELECT DISTINCT user_id::text FROM jobs WHERE removed_at IS NULL"
    ).fetchall()
    return {r[0] for r in rows}


def get_source(conn: psycopg.Connection, user_id: str, source_id: str):
    row = conn.execute(
        "SELECT config FROM sources WHERE id = %s AND user_id = %s",
        (source_id, user_id),
    ).fetchone()
    if row is None:
        return None
    return _source_row_to_model(row[0])


def add_source(conn: psycopg.Connection, user_id: str, source) -> None:
    data = source.model_dump()
    conn.execute(
        "INSERT INTO sources (id, user_id, type, name, secondary, config) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (source.id, user_id, source.type, source.name, source.secondary,
         json.dumps(data)),
    )
    conn.commit()


def update_source(conn: psycopg.Connection, user_id: str, source_id: str, source) -> None:
    data = source.model_dump()
    cur = conn.execute(
        "UPDATE sources SET type=%s, name=%s, secondary=%s, config=%s, "
        "updated_at=NOW() WHERE id=%s AND user_id=%s",
        (source.type, source.name, source.secondary, json.dumps(data),
         source_id, user_id),
    )
    if cur.rowcount == 0:
        raise KeyError(source_id)
    conn.commit()


def delete_source(conn: psycopg.Connection, user_id: str, source_id: str) -> None:
    cur = conn.execute(
        "DELETE FROM sources WHERE id = %s AND user_id = %s",
        (source_id, user_id),
    )
    if cur.rowcount == 0:
        raise KeyError(source_id)
    conn.commit()


def bulk_set_enabled(conn: psycopg.Connection, user_id: str, source_ids: list[str], enabled: bool) -> int:
    """Set `enabled` on every id in `source_ids` owned by `user_id`; ids owned
    by another user (or not found) are silently excluded, not errored -- same
    scoping approach as bulk_set_status. Returns the number of rows updated."""
    if not source_ids:
        return 0
    cur = conn.execute(
        "UPDATE sources SET config = jsonb_set(config, '{enabled}', %s::jsonb), "
        "updated_at = NOW() WHERE user_id = %s AND id = ANY(%s)",
        (json.dumps(enabled), user_id, source_ids),
    )
    count = cur.rowcount
    conn.commit()
    return count


def source_last_run_status(
    conn: psycopg.Connection, source_names: list[str], user_id: str,
) -> dict[str, str]:
    """Return a dict mapping each name in source_names to 'ok', 'failed', or 'never'.

    Looks at the single most recent non-url_check run for user_id.  If no such
    run exists every name maps to 'never'.  Otherwise a name is 'failed' if it
    appears in that run's failed_sources JSON, else 'ok'.
    """
    if not source_names:
        return {}
    row = conn.execute(
        "SELECT failed_sources FROM runs "
        "WHERE user_id = %s AND kind != %s "
        "ORDER BY started_at DESC, id DESC "
        "LIMIT 1",
        (user_id, "url_check"),
    ).fetchone()
    if row is None:
        return {name: "never" for name in source_names}
    failed_set = {entry["name"] for entry in _deserialize_failed_sources(row[0])}
    return {name: ("failed" if name in failed_set else "ok") for name in source_names}


def import_sources(conn: psycopg.Connection, user_id: str, sources: list) -> int:
    """Upsert the importer's sources; returns count of upserted rows.

    A source id already owned by a different user gets a fresh id instead --
    ids travel in shared export files, and an import must never rewrite
    someone else's source (audit M4)."""
    count = 0
    for source in sources:
        owner = conn.execute("SELECT user_id::text FROM sources WHERE id = %s", (source.id,)).fetchone()
        if owner is not None and owner[0] != str(user_id):
            source = source.model_copy(update={"id": uuid.uuid4().hex[:12]})
        data = source.model_dump()
        cur = conn.execute(
            "INSERT INTO sources (id, user_id, type, name, secondary, config) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT(id) DO UPDATE SET "
            "type=excluded.type, name=excluded.name, secondary=excluded.secondary, "
            "config=excluded.config, updated_at=NOW() "
            "WHERE sources.user_id = excluded.user_id",
            (source.id, user_id, source.type, source.name, source.secondary,
             json.dumps(data)),
        )
        count += cur.rowcount
    conn.commit()
    return count


# ---------------------------------------------------------------------------
# Dashboard stats
# ---------------------------------------------------------------------------

def dashboard_stats(conn: psycopg.Connection, user_id: str | None) -> dict:
    """Return aggregate stats for the dashboard header cards."""

    def _count(sql: str, params: tuple = ()) -> int:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else 0

    if user_id is not None:
        total_jobs = _count("SELECT COUNT(*) FROM jobs WHERE user_id = %s", (user_id,))
        new_this_week = _count(
            "SELECT COUNT(*) FROM jobs WHERE user_id = %s AND first_seen_at::timestamptz >= NOW() - INTERVAL '7 days'",
            (user_id,),
        )
        total_sources = _count("SELECT COUNT(*) FROM sources WHERE user_id = %s", (user_id,))
        total_runs = _count(
            "SELECT COUNT(*) FROM runs WHERE kind = 'scrape' AND user_id = %s", (user_id,)
        )
    else:
        total_jobs = _count("SELECT COUNT(*) FROM jobs")
        new_this_week = _count(
            "SELECT COUNT(*) FROM jobs WHERE first_seen_at::timestamptz >= NOW() - INTERVAL '7 days'"
        )
        total_sources = _count("SELECT COUNT(*) FROM sources")
        total_runs = _count("SELECT COUNT(*) FROM runs WHERE kind = 'scrape'")
    return {
        "total_jobs": total_jobs,
        "new_this_week": new_this_week,
        "total_sources": total_sources,
        "total_runs": total_runs,
    }


# ---------------------------------------------------------------------------
# Admin bootstrap
# ---------------------------------------------------------------------------

def claim_unowned_rows(conn: psycopg.Connection, admin_id: str) -> int:
    """Move rows held in jobs_unowned / job_status_history_unowned onto admin_id.

    Migration 0003 parks any job/job_status_history rows that were still
    ownerless at upgrade time (a single-user install upgrading before an
    admin account existed) in these holding tables instead of deleting them,
    since NULL user_id is no longer allowed on the live tables. Once an admin
    exists, those rows belong to them. Returns the number of job rows
    claimed.
    """
    cur = conn.execute(
        "INSERT INTO jobs "
        "(key, title, company, location, location_override, url, posted_date, "
        "source_name, source_id, summary, first_seen_run_id, first_seen_at, "
        "removed_at, emailed_at, status, is_duplicate, duplicate_of, user_id) "
        "SELECT key, title, company, location, location_override, url, posted_date, "
        "source_name, source_id, summary, first_seen_run_id, first_seen_at, "
        "removed_at, emailed_at, status, is_duplicate, duplicate_of, %s "
        "FROM jobs_unowned "
        "ON CONFLICT (user_id, key) DO NOTHING",
        (admin_id,),
    )
    claimed = cur.rowcount
    conn.execute(
        "INSERT INTO job_status_history (user_id, job_key, status, changed_at) "
        "SELECT %s, job_key, status, changed_at FROM job_status_history_unowned",
        (admin_id,),
    )
    conn.execute("DELETE FROM jobs_unowned")
    conn.execute("DELETE FROM job_status_history_unowned")
    conn.commit()
    return claimed


def seed_admin_if_empty(
    conn: psycopg.Connection,
    username: str, email: str, password_hash: str,
    smtp_host: str, smtp_port: int, smtp_user: str, email_from: str, email_to: str,
) -> dict:
    """Create the admin user and seed their settings if the user doesn't exist yet.
    Backfills NULL user_id on existing data rows to the admin's id.
    Returns the admin user dict.
    """
    existing = get_user_by_username(conn, username)
    if existing:
        claim_unowned_rows(conn, existing["id"])
        return existing

    admin = create_user(conn, username, email, password_hash, role="admin")
    admin_id = admin["id"]

    _seed_settings(conn, admin_id, smtp_host, smtp_port, smtp_user, email_from, email_to)

    # Backfill any pre-existing rows from a single-user install.
    conn.execute("UPDATE jobs SET user_id = %s WHERE user_id IS NULL", (admin_id,))
    conn.execute("UPDATE runs SET user_id = %s WHERE user_id IS NULL", (admin_id,))
    conn.execute(
        "UPDATE job_status_history SET user_id = %s WHERE user_id IS NULL", (admin_id,)
    )
    conn.commit()

    claim_unowned_rows(conn, admin_id)
    return admin
