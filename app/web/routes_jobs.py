import functools
import os
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse

from app import db
from app.geocoding.base import GeocoderTransientError
from app.geocoding.factory import get_geocoder
from app.models import JOB_STATUSES as STATUSES
from app.textutils import safe_url_scheme
from app.web import ratelimit
from app.web.auth import require_user
from app.web.flash import flash_redirect
from app.web.pagination import paginate
from app.web.query_params import remove_filter_url, remove_filter_value_url
from app.web.templating import templates

router = APIRouter()

PAGE_SIZE = 25

# Uncached location overrides each make a live geocoder (Nominatim) request,
# so they get a per-user limit (#329) on top of the geocoder's global pacing.
LOCATION_OVERRIDE_LIMIT, LOCATION_OVERRIDE_WINDOW_S = 30, 600
MAX_LOCATION_LENGTH = 200
MAX_NOTES_LENGTH = 5000
MAX_DUPLICATE_OF_LENGTH = 500


def _age_days(first_seen_at: str, removed_at: str | None) -> int:
    start = datetime.fromisoformat(first_seen_at)
    end = datetime.fromisoformat(removed_at) if removed_at else datetime.now(UTC)
    return (end - start).days


def _form_str(form: dict, key: str) -> str:
    value = form.get(key, "")
    return value if isinstance(value, str) else ""


def _secondary_source_ids(conn, user_id: str) -> set[str]:
    return {s.id for s in db.list_sources(conn, user_id) if s.secondary}


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


@functools.lru_cache(maxsize=256)
def _geocode_zip(zip_code: str) -> tuple[float, float] | None:
    """Cached ZIP→(lat, lng). ZIP codes are stable, so caching process-wide
    avoids a Nominatim round-trip on every page render when a zip filter is
    active (issue #B from 2026-09-04 audit, Performance H2 / Security N1)."""
    try:
        result = get_geocoder().geocode(zip_code)
    except Exception:  # noqa: BLE001
        return None
    return (result.lat, result.lng) if result else None


def _active_job_filters(
    request: Request, *, company: str, search: str, source: list[str], removed: str,
    emailed: str, status: list[str], location: str, duplicates: str, state: list[str],
    zip_code: str, radius: str, user: str, users: list[dict],
) -> list[dict]:
    """Build the removable active-filter chips shown above the (collapsible)
    jobs filter panel -- issue #254. One chip per selected value for a
    multi-select filter (source/state/status), one chip for every other
    active field; zip+radius collapse into a single chip since they're one
    combined concept. `removed` only gets a chip when it differs from the
    page's default ("active"), matching the existing "Clear filters" link's
    own condition."""
    chips = []
    if company:
        chips.append({"label": f"Company: {company}", "remove_url": remove_filter_url(request, "/jobs", "company")})
    if search:
        chips.append({"label": f'Search: "{search}"', "remove_url": remove_filter_url(request, "/jobs", "search")})
    for name in source:
        chips.append({
            "label": f"Search name: {name}",
            "remove_url": remove_filter_value_url(request, "/jobs", "source", name),
        })
    if location:
        label = "Other / Unresolved" if location == "__unresolved__" else location
        chips.append({"label": f"Location: {label}", "remove_url": remove_filter_url(request, "/jobs", "location")})
    for s in state:
        chips.append({"label": f"State: {s}", "remove_url": remove_filter_value_url(request, "/jobs", "state", s)})
    if zip_code:
        chips.append({
            "label": f"Near {zip_code} ({radius} mi)",
            "remove_url": remove_filter_url(request, "/jobs", "zip", "radius"),
        })
    if removed != "active":
        label = "All" if removed == "" else "Removed"
        chips.append({"label": f"Listing status: {label}", "remove_url": remove_filter_url(request, "/jobs", "removed")})
    if emailed:
        label = "Emailed" if emailed == "sent" else "Not sent"
        chips.append({"label": f"Emailed: {label}", "remove_url": remove_filter_url(request, "/jobs", "emailed")})
    for code in status:
        label = "No status" if code == "none" else STATUSES.get(code, code)
        chips.append({"label": f"Status: {label}", "remove_url": remove_filter_value_url(request, "/jobs", "status", code)})
    if duplicates:
        label = "Include" if duplicates == "include" else "Only duplicates"
        chips.append({"label": f"Duplicates: {label}", "remove_url": remove_filter_url(request, "/jobs", "duplicates")})
    if user:
        username = next((u["username"] for u in users if u["id"] == user), user)
        chips.append({"label": f"User: {username}", "remove_url": remove_filter_url(request, "/jobs", "user")})
    return chips


@router.get("/jobs", response_class=HTMLResponse)
def jobs(
    request: Request, page: str = "1", sort: str = "",
    direction: str = Query("", alias="dir"),
    company: str = "", search: str = "",
    source: Annotated[list[str], Query()] = [],  # noqa: B006
    removed: str = "active", emailed: str = "",
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    location: str = "", duplicates: str = "",
    state: Annotated[list[str], Query()] = [],  # noqa: B006
    zip_code: str = Query("", alias="zip"), radius: str = "25",
    user: str = "",
    current_user: dict = Depends(require_user),
):
    zip_lat: float | None = None
    zip_lng: float | None = None
    radius_miles: float | None = None
    zip_error = False
    if zip_code:
        coords = _geocode_zip(zip_code)
        if coords:
            zip_lat, zip_lng = coords
            radius_miles = float(radius) if radius in ("10", "25", "50", "100") else 25.0
        else:
            zip_error = True
    source_name = source or None
    status_filter = status or None
    state_filter = state or None
    is_admin = current_user["role"] == "admin"
    # Admins see all users by default; the user dropdown narrows to a specific user.
    # Non-admins are always scoped to their own data regardless of query params.
    if is_admin:
        filter_user_id = user if user else None
    else:
        filter_user_id = current_user["id"]
    with request.app.state.pool.connection() as conn:
        secondary_ids = _secondary_source_ids(conn, current_user["id"])
        total = db.count_jobs(
            conn, company=company or None, source_name=source_name,
            removed=removed or None, emailed=emailed or None, status=status_filter,
            location=location or None, duplicates=duplicates or None, state=state_filter,
            zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
            user_id=filter_user_id, search=search or None,
        )
        pagination = paginate(total, page, PAGE_SIZE)
        rows = db.list_jobs(
            conn, limit=PAGE_SIZE, offset=pagination.offset, sort=sort, direction=direction,
            company=company or None, source_name=source_name,
            removed=removed or None, emailed=emailed or None, status=status_filter,
            location=location or None, duplicates=duplicates or None, state=state_filter,
            zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
            user_id=filter_user_id, search=search or None,
        )
        history = db.get_job_status_history(conn, [(row["user_id"], row["key"]) for row in rows])
        for row in rows:
            row["age_days"] = _age_days(row["first_seen_at"], row["removed_at"])
            row["safe_url"] = safe_url_scheme(row["url"])
            row["is_secondary"] = row["source_id"] in secondary_ids
            row["history"] = [
                {"status_label": STATUSES.get(entry["status"], "No status"), "changed_at": entry["changed_at"]}
                for entry in history.get((row["user_id"], row["key"]), [])
            ]
        source_names = db.list_job_source_names(conn, user_id=filter_user_id)
        locations = db.list_job_locations(conn, filter_user_id)
        states = db.list_job_states(conn, filter_user_id)
        users = db.list_users(conn) if is_admin else []
    active_filters = _active_job_filters(
        request, company=company, search=search, source=source, removed=removed,
        emailed=emailed, status=status, location=location, duplicates=duplicates,
        state=state, zip_code=zip_code, radius=radius, user=user, users=users,
    )
    return templates.TemplateResponse(request, "jobs.html", {
        "jobs": rows, "pagination": pagination, "source_names": source_names,
        "locations": locations, "states": states,
        "statuses": STATUSES, "is_admin": is_admin, "users": users,
        "current_user_id": current_user["id"],
        "active_filters": active_filters,
        "filters": {
            "company": company, "search": search, "source": source, "removed": removed,
            "emailed": emailed, "status": status, "location": location, "duplicates": duplicates,
            "state": state, "zip": zip_code, "radius": radius, "zip_error": zip_error,
            "user": user,
        },
    })


@router.get("/jobs/map", response_class=HTMLResponse)
def jobs_map(
    request: Request,
    company: str = "", search: str = "",
    source: Annotated[list[str], Query()] = [],  # noqa: B006
    location: str = "", removed: str = "active", emailed: str = "",
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    state: Annotated[list[str], Query()] = [],  # noqa: B006
    zip_code: str = Query("", alias="zip"), radius: str = "25",
    current_user: dict = Depends(require_user),
):
    is_admin = current_user["role"] == "admin"
    filter_user_id = None if is_admin else current_user["id"]
    with request.app.state.pool.connection() as conn:
        source_names = db.list_job_source_names(conn, user_id=filter_user_id)
        locations = db.list_job_locations(conn, filter_user_id)
        states = db.list_job_states(conn, filter_user_id)
    return templates.TemplateResponse(request, "jobs_map.html", {
        "source_names": source_names, "locations": locations, "states": states,
        "carto_api_key": os.environ.get("CARTO_API_KEY", ""),
        "filters": {
            "company": company, "search": search, "source": source, "location": location,
            "removed": removed, "emailed": emailed, "status": status,
            "state": state, "zip": zip_code, "radius": radius, "zip_error": False,
        },
    })


@router.get("/jobs/map/data")
def jobs_map_data(
    request: Request,
    company: str = "", source: Annotated[list[str], Query()] = [],  # noqa: B006
    location: str = "", removed: str = "active", emailed: str = "",
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    state: Annotated[list[str], Query()] = [],  # noqa: B006
    zip_code: str = Query("", alias="zip"), radius: str = "25",
    search: str = "",
    current_user: dict = Depends(require_user),
):
    zip_lat: float | None = None
    zip_lng: float | None = None
    radius_miles: float | None = None
    if zip_code:
        coords = _geocode_zip(zip_code)
        if coords:
            zip_lat, zip_lng = coords
            radius_miles = float(radius) if radius in ("10", "25", "50", "100") else 25.0
    is_admin = current_user["role"] == "admin"
    filter_user_id = None if is_admin else current_user["id"]
    with request.app.state.pool.connection() as conn:
        settings = db.get_settings(conn, current_user["id"])
        hide_not_interested = settings is None or settings["hide_not_interested_on_map"]
        exclude_status = "not_interested" if hide_not_interested and "not_interested" not in status else None
        rows = db.list_mappable_jobs(
            conn, company=company or None, source_name=source or None, location=location or None,
            removed=removed or None, emailed=emailed or None, status=status or None,
            exclude_status=exclude_status,
            state=state or None,
            zip_lat=zip_lat, zip_lng=zip_lng, radius_miles=radius_miles,
            user_id=filter_user_id, search=search or None,
        )
    grouped: dict[tuple, dict] = {}
    for row in rows:
        key = (row["lat"], row["lng"])
        entry = grouped.setdefault(key, {
            "lat": row["lat"], "lng": row["lng"], "display_name": row["display_name"], "jobs": [],
        })
        entry["jobs"].append({
            "key": row["key"], "title": row["title"], "company": row["company"],
            "url": safe_url_scheme(row["url"]),
            "is_overridden": row["is_overridden"],
        })
    return list(grouped.values())


@router.post("/jobs/status")
async def update_job_status(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    key = _form_str(form, "key")
    status = _form_str(form, "status") or None
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    try:
        with request.app.state.pool.connection() as conn:
            db.set_job_status(conn, current_user["id"], key, status)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")
    message = f"Marked as {STATUSES[status]}." if status else "Status cleared."
    if _wants_json(request):
        return JSONResponse({"ok": True, "message": message, "status": status})
    return flash_redirect("/jobs", message)


@router.post("/jobs/bulk-status")
async def bulk_update_job_status(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = await request.form()
    keys = [k for k in form.getlist("keys") if isinstance(k, str)]
    raw_status = _form_str(dict(form.items()), "status")
    if raw_status == "":
        raise HTTPException(status_code=400, detail="Choose a status")
    status = None if raw_status == "none" else raw_status
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status")
    if len(keys) > 200:
        raise HTTPException(status_code=400, detail="Too many jobs selected (max 200).")
    with request.app.state.pool.connection() as conn:
        count = db.bulk_set_status(conn, current_user["id"], keys, status)
    return flash_redirect("/jobs", f"Updated {count} job(s).")


@router.post("/jobs/remove")
async def remove_job(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    key = _form_str(form, "key")
    if not key:
        raise HTTPException(status_code=400, detail="Missing job key")
    with request.app.state.pool.connection() as conn:
        try:
            db.mark_job_removed(conn, current_user["id"], key)
        except KeyError:
            raise HTTPException(status_code=404, detail="Job not found")
        if _wants_json(request):
            row = conn.execute(
                "SELECT removed_at FROM jobs WHERE user_id = %s AND key = %s",
                (current_user["id"], key),
            ).fetchone()
            return JSONResponse({"ok": True, "message": "Job marked as removed.", "removed_at": row[0] if row else None})
    return flash_redirect("/jobs", "Job marked as removed.")


@router.post("/jobs/duplicate")
async def update_job_duplicate(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    key = _form_str(form, "key")
    action = _form_str(form, "action")
    duplicate_of = _form_str(form, "duplicate_of").strip() or None

    if not key:
        raise HTTPException(status_code=400, detail="Missing job key")
    if duplicate_of is not None and len(duplicate_of) > MAX_DUPLICATE_OF_LENGTH:
        raise HTTPException(status_code=400, detail="Duplicate reference is too long")

    with request.app.state.pool.connection() as conn:
        try:
            if action == "clear":
                db.clear_job_duplicate(conn, current_user["id"], key)
                message = "Duplicate flag cleared."
            else:
                db.set_job_duplicate(conn, current_user["id"], key, duplicate_of)
                message = "Marked as duplicate."
        except KeyError:
            raise HTTPException(status_code=404, detail="Job not found")

    if _wants_json(request):
        return JSONResponse({
            "ok": True, "message": message,
            "is_duplicate": action != "clear",
            "duplicate_of": duplicate_of if action != "clear" else None,
        })
    return flash_redirect("/jobs", message)


@router.post("/jobs/notes")
async def update_job_notes(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    key = _form_str(form, "key")
    if not key:
        raise HTTPException(status_code=400, detail="Missing job key")
    notes = _form_str(form, "notes")
    if len(notes) > MAX_NOTES_LENGTH:
        raise HTTPException(status_code=400, detail=f"Notes can be at most {MAX_NOTES_LENGTH} characters.")
    try:
        with request.app.state.pool.connection() as conn:
            db.set_job_notes(conn, current_user["id"], key, notes)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")
    if _wants_json(request):
        return JSONResponse({"ok": True, "message": "Notes saved.", "notes": notes})
    return flash_redirect("/jobs", "Notes saved.")


@router.post("/jobs/location-override")
async def update_location_override(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    key = _form_str(form, "key")
    location = _form_str(form, "location").strip()

    if not key:
        raise HTTPException(status_code=400, detail="Missing job key")

    if len(location) > MAX_LOCATION_LENGTH:
        raise HTTPException(status_code=400, detail="Location is too long")

    if not location:
        with request.app.state.pool.connection() as conn:
            try:
                db.clear_location_override(conn, current_user["id"], key)
            except KeyError:
                raise HTTPException(status_code=404, detail="Job not found")
        return JSONResponse({"ok": True, "message": "Location override cleared."})

    with request.app.state.pool.connection() as conn:
        cached = db.get_geocoded_location(conn, location)

    if cached is None and not ratelimit.check(
        f"location-override:{current_user['id']}", LOCATION_OVERRIDE_LIMIT, LOCATION_OVERRIDE_WINDOW_S,
    ):
        # Only uncached lookups count: they're the ones that reach Nominatim (#329).
        raise HTTPException(status_code=429, detail="Too many location lookups. Try again in a few minutes.")

    if cached is not None:
        display_name, city, region, country = (
            cached["display_name"], cached["city"], cached["region"], cached["country"],
        )
        lat, lng, provider = cached["lat"], cached["lng"], cached["provider"]
    else:
        geocoder = get_geocoder()
        # Nominatim is a blocking `requests` call; run_in_threadpool keeps it
        # off the single asyncio event loop thread (see #133) the same way
        # /sources/test-preview already does for adapter fetches.
        try:
            result = await run_in_threadpool(geocoder.geocode, location)
        except GeocoderTransientError:
            result = None
        if result is None:
            raise HTTPException(status_code=400, detail="Location could not be resolved on the map")
        display_name, city, region, country = result.display_name, result.city, result.region, result.country
        lat, lng, provider = result.lat, result.lng, geocoder.name

    with request.app.state.pool.connection() as conn:
        try:
            db.set_location_override(
                conn, current_user["id"], key, location,
                display_name=display_name, city=city, region=region, country=country,
                lat=lat, lng=lng, provider=provider,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="Job not found")

    return JSONResponse({
        "ok": True, "message": "Location override saved.",
        "display_name": display_name,
        "location_override": location,
    })
