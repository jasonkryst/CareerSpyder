"""Host-header allowlist that follows the environment (#334).

Starlette's TrustedHostMiddleware fixes its allowlist when the app is built.
This wrapper resolves it from ALLOWED_HOSTS / PUBLIC_BASE_URL (see
``config_checks.resolve_allowed_hosts``) and delegates to Starlette's own
middleware, caching one instance per distinct configuration. In production
the environment never changes, so there's one instance; tests can change the
variables per test without depending on import order.
"""
import os

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.web.config_checks import public_base_url, resolve_allowed_hosts


class EnvTrustedHostMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._by_config: dict[tuple[str, str | None], TrustedHostMiddleware] = {}

    def _current(self) -> TrustedHostMiddleware:
        key = (os.environ.get("ALLOWED_HOSTS", ""), public_base_url())
        middleware = self._by_config.get(key)
        if middleware is None:
            middleware = TrustedHostMiddleware(self.app, allowed_hosts=resolve_allowed_hosts(*key))
            self._by_config[key] = middleware
        return middleware

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._current()(scope, receive, send)
