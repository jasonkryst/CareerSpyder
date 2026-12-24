"""Public confirmation page for digest recipients (#335).

GET shows the request and a button; only the POST confirms, so a mail
scanner that prefetches the link can't confirm an address on its own.
"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import db, digest_recipients
from app.web.templating import templates

router = APIRouter()


def _lookup(request: Request, token: str):
    parsed = digest_recipients.read_token(request.app.state.secret_key, token)
    if parsed is None:
        return None, None
    user_id, email = parsed
    with request.app.state.pool.connection() as conn:
        try:
            user = db.get_user_by_id(conn, user_id)
        except Exception:  # noqa: BLE001 -- a malformed id in a validly signed token
            return None, None
    if user is None or not user["is_active"]:
        return None, None
    return user, email


def _invalid(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "digest_recipient_confirm.html",
        {"error": "This confirmation link is invalid or has expired."}, status_code=400,
    )


@router.get("/digest-recipients/confirm", response_class=HTMLResponse)
def confirm_form(request: Request, token: str = ""):
    user, email = _lookup(request, token)
    if user is None:
        return _invalid(request)
    return templates.TemplateResponse(
        request, "digest_recipient_confirm.html",
        {"token": token, "email": email, "username": user["username"]},
    )


@router.post("/digest-recipients/confirm", response_class=HTMLResponse)
async def confirm(request: Request):
    form = await request.form()
    token = form.get("token")
    user, email = _lookup(request, token if isinstance(token, str) else "")
    if user is None or email is None:
        return _invalid(request)
    with request.app.state.pool.connection() as conn:
        db.mark_recipient_verified(conn, user["id"], email)
    return templates.TemplateResponse(
        request, "digest_recipient_confirm.html",
        {"confirmed": True, "email": email, "username": user["username"]},
    )
