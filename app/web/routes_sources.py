import asyncio
import logging

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request

log = logging.getLogger(__name__)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError

from app import db
from app.adapters import ADAPTERS
from app.platform_detector import detect, report_unsupported
from app.security.ssrf_guard import (
    MAX_RESPONSE_BYTES,
    UNSAFE_URL_MESSAGE,
    ResponseDeadlineError,
    ResponseTooLargeError,
    UnsafeUrlError,
)
from app.textutils import safe_url_scheme
from app.web import ratelimit
from app.web.auth import require_user
from app.web.flash import flash_redirect
from app.web.pagination import paginate
from app.web.query_params import remove_filter_url
from app.web.source_form import echo_source, source_from_form
from app.web.templating import templates
from app.web.validation import fmt_validation_error

router = APIRouter()

# Caps concurrent Playwright browser launches from /sources/test-preview.
# Without this, rapid repeated clicks each spin up a full Chromium process;
# 3 in-flight at once is enough headroom for normal use (audit finding M3).
_preview_semaphore = asyncio.Semaphore(3)

# Per-user limits on the endpoints that do outbound or expensive work
# (#325, #329). The semaphore above caps concurrency for everyone; these
# stop one member from keeping it (or the GitHub token) busy on their own.
PREVIEW_LIMIT, PREVIEW_WINDOW_S = 10, 600
DETECT_LIMIT, DETECT_WINDOW_S = 20, 600
REPORT_LIMIT, REPORT_WINDOW_S = 3, 3600
_LIMITED = "Too many requests. Try again in a few minutes."

PAGE_SIZE = 25

_SOURCE_SORT_KEYS = {
    "name": lambda s: (s.name or "").lower(),
    "type": lambda s: (s.type or "").lower(),
    "company": lambda s: (s.company or "").lower(),
}


@router.get("/sources", response_class=HTMLResponse)
def list_sources(
    request: Request,
    page: str = "1",
    sort: str = "",
    direction: str = Query("", alias="dir"),
    source_type: str = Query("", alias="type"),
    enabled_filter: str = Query("", alias="enabled"),
    current_user: dict = Depends(require_user),
):
    with request.app.state.pool.connection() as conn:
        all_sources = db.list_sources(conn, current_user["id"])
        health = db.source_last_run_status(conn, [s.name for s in all_sources], current_user["id"])
    available_types = sorted({s.type for s in all_sources})
    if source_type:
        all_sources = [s for s in all_sources if s.type == source_type]
    if enabled_filter == "true":
        all_sources = [s for s in all_sources if s.enabled]
    elif enabled_filter == "false":
        all_sources = [s for s in all_sources if not s.enabled]
    key_fn = _SOURCE_SORT_KEYS.get(sort)
    if key_fn:
        all_sources = sorted(all_sources, key=key_fn, reverse=(direction == "desc"))
    pagination = paginate(len(all_sources), page, PAGE_SIZE)
    sources = all_sources[pagination.offset : pagination.offset + PAGE_SIZE]
    active_filters = []
    if source_type:
        active_filters.append({
            "label": f"Type: {source_type}",
            "remove_url": remove_filter_url(request, "/sources", "type"),
        })
    if enabled_filter:
        label = "Enabled only" if enabled_filter == "true" else "Disabled only"
        active_filters.append({
            "label": f"Status: {label}",
            "remove_url": remove_filter_url(request, "/sources", "enabled"),
        })
    return templates.TemplateResponse(
        request, "sources_list.html", {
            "sources": sources, "pagination": pagination,
            "available_types": available_types,
            "filters": {"type": source_type, "enabled": enabled_filter},
            "active_filters": active_filters,
            "health": health,
        },
    )


@router.post("/sources/bulk-toggle")
async def bulk_toggle_sources(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = await request.form()
    ids = [i for i in form.getlist("ids") if isinstance(i, str)]
    raw_enabled = form.get("enabled")
    if raw_enabled not in ("true", "false"):
        raise HTTPException(status_code=400, detail="Choose enable or disable")
    enabled = raw_enabled == "true"
    if len(ids) > 200:
        raise HTTPException(status_code=400, detail="Too many sources selected (max 200).")
    with request.app.state.pool.connection() as conn:
        count = db.bulk_set_enabled(conn, current_user["id"], ids, enabled)
    verb = "Enabled" if enabled else "Disabled"
    return flash_redirect("/sources", f"{verb} {count} source(s).")


@router.post("/sources/{source_id}/delete")
def delete_source(
    request: Request,
    source_id: str,
    current_user: dict = Depends(require_user),
):
    with request.app.state.pool.connection() as conn:
        try:
            db.delete_source(conn, current_user["id"], source_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Source not found")
    return flash_redirect("/sources", "Source deleted.")


@router.get("/sources/new", response_class=HTMLResponse)
def new_source_form(
    request: Request,
    current_user: dict = Depends(require_user),
):
    return templates.TemplateResponse(request, "source_form.html", {"source": None, "action": "/sources/new"})


@router.post("/sources/new")
async def create_source(
    request: Request,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    # A new source always gets a server-minted id; a submitted one could
    # collide with (and 500 on) another user's source id.
    form.pop("id", None)
    try:
        source = source_from_form(form)
    except ValidationError as exc:
        return templates.TemplateResponse(
            request,
            "source_form.html",
            {"source": echo_source(form), "action": "/sources/new", "error": fmt_validation_error(exc)},
            status_code=400,
        )
    with request.app.state.pool.connection() as conn:
        db.add_source(conn, current_user["id"], source)
    return flash_redirect("/sources", "Source added.")


@router.get("/sources/{source_id}/edit", response_class=HTMLResponse)
def edit_source_form(
    request: Request,
    source_id: str,
    current_user: dict = Depends(require_user),
):
    with request.app.state.pool.connection() as conn:
        source = db.get_source(conn, current_user["id"], source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return templates.TemplateResponse(
        request, "source_form.html", {"source": source, "action": f"/sources/{source_id}/edit"}
    )


@router.post("/sources/{source_id}/edit")
async def update_source(
    request: Request,
    source_id: str,
    current_user: dict = Depends(require_user),
):
    form = dict((await request.form()).items())
    action = f"/sources/{source_id}/edit"
    try:
        source = source_from_form(form)
    except ValidationError as exc:
        return templates.TemplateResponse(
            request,
            "source_form.html",
            {"source": echo_source(form), "action": action, "error": fmt_validation_error(exc)},
            status_code=400,
        )
    # The id is determined by the URL path, not by whatever the (hidden)
    # form field carried — prevents a tampered hidden field from rewriting
    # a different source's id.
    source.id = source_id
    with request.app.state.pool.connection() as conn:
        try:
            db.update_source(conn, current_user["id"], source_id, source)
        except KeyError:
            raise HTTPException(status_code=404, detail="Source not found")
    return flash_redirect("/sources", "Source saved.")


@router.post("/sources/test-preview")
async def test_source_preview(
    request: Request,
    current_user: dict = Depends(require_user),
):
    if not ratelimit.check(f"test-preview:{current_user['id']}", PREVIEW_LIMIT, PREVIEW_WINDOW_S):
        return JSONResponse({"error": _LIMITED}, status_code=429)
    form = dict((await request.form()).items())
    try:
        source = source_from_form(form)
    except ValidationError as exc:
        return {"error": fmt_validation_error(exc)}
    try:
        # Adapters raise heterogeneous exceptions (requests, BeautifulSoup
        # selectors, Playwright) — this endpoint's job is to report any of
        # them back to the UI as a preview error, not to crash.
        async with _preview_semaphore:
            jobs: list = await run_in_threadpool(ADAPTERS[source.type], source)
    except UnsafeUrlError:
        return {"error": UNSAFE_URL_MESSAGE}
    except ResponseTooLargeError:
        return {"error": f"That page is too large to fetch (over {MAX_RESPONSE_BYTES // (1024 * 1024)} MB)."}
    except ResponseDeadlineError:
        return {"error": "That page took too long to load. Try again later."}
    except Exception as exc:
        log.exception("Source preview error: %s", type(exc).__name__)
        return {"error": "Could not fetch this source — check the URL and settings, then try again."}
    return {"jobs": [{"title": j.title, "url": safe_url_scheme(j.url)} for j in jobs]}


@router.post("/sources/detect-platform")
async def detect_platform(
    request: Request,
    current_user: dict = Depends(require_user),
):
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Request body must be JSON")
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    if not ratelimit.check(f"detect-platform:{current_user['id']}", DETECT_LIMIT, DETECT_WINDOW_S):
        raise HTTPException(status_code=429, detail=_LIMITED)
    result = await run_in_threadpool(detect, url)
    return {
        "platform_type": result.platform_type,
        "confidence": result.confidence,
        "fields": result.fields,
        "message": result.message,
    }


@router.post("/sources/report-unsupported")
async def report_platform_unsupported(
    request: Request,
    current_user: dict = Depends(require_user),
):
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Request body must be JSON")
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    if not ratelimit.check(f"report-unsupported:{current_user['id']}", REPORT_LIMIT, REPORT_WINDOW_S):
        raise HTTPException(status_code=429, detail=_LIMITED)
    # Only an admin's report goes out under the server's GITHUB_TOKEN (#325);
    # a member gets the prefilled new-issue link and files it themselves.
    use_token = current_user["role"] == "admin"
    try:
        return await run_in_threadpool(lambda: report_unsupported(url, use_token=use_token))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except requests.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not create GitHub issue") from exc
