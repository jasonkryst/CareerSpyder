import os

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.web.config_checks import public_base_url, session_cookie_secure

# Defense-in-depth response headers — clickjacking, MIME-sniffing, referrer
# leakage.  See SECURITY.md for the full security model.
_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    # #332: the app uses none of these; deny them so injected or third-party
    # script can't either. COOP isolates the window from pages it opens.
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
        "interest-cohort=()"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
}

# HSTS only when the site is served over HTTPS (#332); a plain-HTTP LAN
# install must not be told to refuse HTTP. No `preload`: that's a one-way
# commitment for the whole domain and is the operator's call.
_HSTS = "max-age=31536000; includeSubDomains"


def _build_csp() -> str:
    # script-src/style-src allow 'unsafe-inline': base.html and source_form.html
    # have small inline <script> blocks and the app has no nonce plumbing.
    # This CSP's real value is frame-ancestors/object-src, not script whitelisting.
    script_src = "script-src 'self' 'unsafe-inline'"
    connect_src_directive = ""
    # Read per-request (not cached at import time) so GA_MEASUREMENT_ID can be
    # toggled per-test; in production the env var is set once at container
    # start anyway, so this costs nothing extra.
    if os.environ.get("GA_MEASUREMENT_ID"):
        script_src += " https://www.googletagmanager.com"
        connect_src_directive = (
            " connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com;"
        )
    return (
        "default-src 'self'; img-src 'self' data: https://*.basemaps.cartocdn.com; "
        f"style-src 'self' 'unsafe-inline'; {script_src};{connect_src_directive} "
        "frame-ancestors 'none'; object-src 'none'; "
        # #332: cheap backstops given 'unsafe-inline' above -- an injected
        # <base href> can't re-point relative script URLs, and an injected
        # <form> can't post to another origin.
        "base-uri 'none'; form-action 'self'"
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        for name, value in _HEADERS.items():
            response.headers[name] = value
        response.headers["Content-Security-Policy"] = _build_csp()
        if session_cookie_secure(public_base_url()):
            response.headers["Strict-Transport-Security"] = _HSTS
        # Pages, JSON and exports carry per-user data (invite tokens, notes,
        # settings.json): never store them in the browser or a proxy cache,
        # where they'd outlive logout (#332). Responses that chose their own
        # policy -- static assets, the service worker -- keep it.
        if "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response
