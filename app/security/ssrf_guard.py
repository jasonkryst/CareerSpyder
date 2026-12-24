import ipaddress
import logging
import re
import socket
import sys
import threading
from collections.abc import Callable
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    NameResolutionError,
    NewConnectionError,
)
from urllib3.response import BaseHTTPResponse
from urllib3.util import connection as _u3conn

logger = logging.getLogger(__name__)

_ALLOWED_SCHEMES = {"http", "https"}
_DEFAULT_MAX_REDIRECTS = 5
_DEFAULT_TIMEOUT = 30
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

UNSAFE_URL_MESSAGE = "That URL points to a private or internal network address, which isn't allowed."


# Outbound responses are untrusted in size and pace (#328). Every guarded
# request reads at most MAX_RESPONSE_BYTES of *decoded* body (so a gzip bomb
# counts at its inflated size) and must finish -- headers, body, redirects --
# within TOTAL_DEADLINE_S. requests' own `timeout` is only a per-read idle
# limit, which a server dripping one byte at a time never trips.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
TOTAL_DEADLINE_S = 60.0
_READ_CHUNK = 64 * 1024


class UnsafeUrlError(ValueError):
    pass


class ResponseTooLargeError(requests.RequestException):
    """The response body exceeded the byte cap."""


class ResponseDeadlineError(requests.Timeout):
    """The request did not finish within its total deadline."""


_active = threading.local()


class _Deadline:
    """Watchdog for one safe_request call. When the deadline passes, every
    socket the call has opened is shut down from the timer thread, which
    unblocks a recv() that is waiting on a slow server."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self.expired = False
        self._socks: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self):
        _active.deadline = self
        self._timer.start()
        return self

    def __exit__(self, *exc):
        self._timer.cancel()
        _active.deadline = None
        return False

    def track(self, sock: socket.socket) -> None:
        with self._lock:
            self._socks.append(sock)
            expired = self.expired
        if expired:
            _shutdown(sock)

    def _expire(self) -> None:
        with self._lock:
            self.expired = True
            socks = list(self._socks)
        for sock in socks:
            _shutdown(sock)

    def error(self) -> ResponseDeadlineError:
        return ResponseDeadlineError(f"Request did not finish within {self.seconds:g}s")


def _shutdown(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _read_capped(response: requests.Response, max_bytes: int, deadline: _Deadline) -> None:
    """Read a streamed response's body into response._content, enforcing the
    byte cap on decoded bytes. Responses whose `raw` isn't a urllib3 response
    (test doubles) are left untouched."""
    raw = getattr(response, "raw", None)
    if not isinstance(raw, BaseHTTPResponse):
        return
    body = bytearray()
    while True:
        if deadline.expired:
            raise deadline.error()
        # urllib3 >= 2.6 bounds the *decompressed* output of read(amt), so one
        # call can't inflate a bomb past _READ_CHUNK either.
        chunk = raw.read(_READ_CHUNK, decode_content=True)
        if not chunk:
            break
        body += chunk
        if len(body) > max_bytes:
            response.close()
            raise ResponseTooLargeError(f"Response body exceeded {max_bytes} bytes")
    response._content = bytes(body)
    response._content_consumed = True


def cap_html(html: str, max_bytes: int | None = None) -> str:
    """Byte cap for HTML a headless browser rendered (#328): the browser path
    can't stream, so the rendered document is checked once, as UTF-8."""
    limit = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    if len(html.encode("utf-8")) > limit:
        raise ResponseTooLargeError(f"Rendered page exceeded {limit} bytes")
    return html


def _is_disallowed_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    # is_global excludes CGNAT (100.64/10 -- Tailscale), benchmarking, and the
    # other special-purpose ranges the individual is_* flags miss (audit M2).
    return (
        not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_reserved or ip.is_multicast or ip.is_unspecified
    )


def _resolve_public_ip(host: str, port: int | None) -> str:
    """Resolve `host`, reject it if *any* answer is non-public, and return the
    address to dial -- the caller connects to exactly this IP (no second lookup)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"Could not resolve host: {host!r}") from exc
    for info in infos:
        if _is_disallowed_ip(str(info[4][0])):
            logger.info("Blocked outbound request to %s (resolves to %s)", host, info[4][0])
            raise UnsafeUrlError(UNSAFE_URL_MESSAGE)
    return str(infos[0][4][0])


def assert_safe_url(url: str) -> None:
    """Raises UnsafeUrlError unless `url` is http(s) and its host resolves only
    to public addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES:
        raise UnsafeUrlError(f"Disallowed URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise UnsafeUrlError("URL has no hostname")
    _resolve_public_ip(parsed.hostname, parsed.port)


class _PinnedConnectionMixin:
    """Resolve-validate-connect in one step, closing the DNS-rebinding window
    between assert_safe_url's lookup and urllib3's own. TLS SNI and certificate
    checks still use the hostname (urllib3 takes those from self.host)."""

    def _new_conn(self):
        # Mirrors urllib3's own HTTPConnection._new_conn exception mapping
        # (see urllib3.connection.HTTPConnection._new_conn) so callers still
        # see the same ConnectTimeoutError/NewConnectionError/NameResolutionError
        # -> requests.exceptions.{ConnectTimeout,ConnectionError} behavior they'd
        # get from an unpinned connection. UnsafeUrlError (a ValueError) is
        # raised by _resolve_public_ip before the try below and propagates
        # unchanged -- it must never be caught and rewrapped here.
        ip = _resolve_public_ip(self._dns_host, self.port)
        try:
            sock = _u3conn.create_connection(
                (ip, self.port),
                self.timeout,
                source_address=self.source_address,
                socket_options=self.socket_options,
            )
        except socket.gaierror as exc:
            # Unreachable in practice: `ip` above is already a literal address,
            # so create_connection's own getaddrinfo can't fail to resolve it.
            # Kept only to mirror urllib3's mapping exactly.
            raise NameResolutionError(self.host, self, exc) from exc
        except TimeoutError as exc:
            raise ConnectTimeoutError(
                self,
                f"Connection to {self.host} timed out. (connect timeout={self.timeout})",
            ) from exc
        except OSError as exc:
            raise NewConnectionError(
                self, f"Failed to establish a new connection: {exc}"
            ) from exc
        deadline = getattr(_active, "deadline", None)
        if deadline is not None:
            deadline.track(sock)
        sys.audit("http.client.connect", self, self.host, self.port)
        return sock


class _PinnedHTTPConnection(_PinnedConnectionMixin, HTTPConnection):
    pass


class _PinnedHTTPSConnection(_PinnedConnectionMixin, HTTPSConnection):
    pass


class _PinnedHTTPPool(HTTPConnectionPool):
    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _PinnedHTTPSConnection


class _PinnedAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _PinnedHTTPPool, "https": _PinnedHTTPSPool}


def _guarded_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # an env proxy would dial the target itself, unpinned
    adapter = _PinnedAdapter()
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def safe_request(method: str, url: str, *, max_redirects: int = _DEFAULT_MAX_REDIRECTS,
                  max_bytes: int | None = None, deadline: float | None = None,
                  **kwargs) -> requests.Response:
    """requests.request wrapper that SSRF-validates every hop, dials only
    the validated address, caps the decoded body at `max_bytes` (default
    MAX_RESPONSE_BYTES) and fails with ResponseDeadlineError if the whole
    exchange takes longer than `deadline` seconds (default TOTAL_DEADLINE_S).
    The returned response's body is already read."""
    assert_safe_url(url)
    kwargs["allow_redirects"] = False
    kwargs["stream"] = True
    kwargs.setdefault("timeout", _DEFAULT_TIMEOUT)
    cap = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    current_url = url
    with _guarded_session() as session, _Deadline(
        TOTAL_DEADLINE_S if deadline is None else deadline,
    ) as watchdog:
        try:
            for _ in range(max_redirects + 1):
                response = session.request(method, current_url, **kwargs)
                if response.is_redirect or response.is_permanent_redirect:
                    location = response.headers.get("Location")
                    if not location:
                        _read_capped(response, cap, watchdog)
                        return response
                    response.close()
                    current_url = urljoin(current_url, location)
                    assert_safe_url(current_url)
                    continue
                _read_capped(response, cap, watchdog)
                return response
        except (ResponseDeadlineError, ResponseTooLargeError, UnsafeUrlError):
            raise
        except Exception as exc:
            # A socket the watchdog shut down surfaces as whatever the read
            # was doing (ConnectionError, ProtocolError, ...): report the cause.
            if watchdog.expired:
                raise watchdog.error() from exc
            raise
    raise UnsafeUrlError(f"Too many redirects (> {max_redirects})")


def safe_get(url: str, **kwargs) -> requests.Response:
    return safe_request("GET", url, **kwargs)


def safe_post(url: str, **kwargs) -> requests.Response:
    return safe_request("POST", url, **kwargs)


def safe_head(url: str, **kwargs) -> requests.Response:
    kwargs.pop("allow_redirects", None)  # redirects are always followed hop-by-hop
    return safe_request("HEAD", url, **kwargs)


def make_route_handler(check: Callable[[str], None] = assert_safe_url):
    """Playwright route handler enforcing `check` on every request.

    page.route only sees the first URL of a redirect chain -- Chromium follows
    3xx hops unrouted (audit H4, verified against Playwright 1.62). So for
    documents the handler fetches hop-by-hop itself, vets every Location, and
    fulfils the final response. Subresources are vetted on their first URL.
    """

    def _handle(route) -> None:
        request = route.request
        # data:/blob:/about: URLs resolve in the renderer without a network
        # request, so Playwright never routes them through here -- check()
        # (http(s)-only) never sees, and so never blocks, those schemes.
        try:
            check(request.url)
        except UnsafeUrlError:
            route.abort("blockedbyclient")
            return
        if request.resource_type != "document":
            route.continue_()
            return
        url = request.url
        for _ in range(_DEFAULT_MAX_REDIRECTS + 1):
            try:
                response = route.fetch(url=url, max_redirects=0)
            except Exception:  # noqa: BLE001 -- route.fetch raises heterogeneous
                # Playwright/network errors (DNS failure, connection refused,
                # timeout); any of them must abort the route rather than
                # escape, or the route is never resolved and page.goto()
                # stalls until its own 30s timeout.
                logger.info("Browser guard: fetch failed for %s", url)
                route.abort("failed")
                return
            location = response.headers.get("location")
            if not (300 <= response.status < 400 and location):
                route.fulfill(response=response)
                return
            url = urljoin(url, location)
            try:
                check(url)
            except UnsafeUrlError:
                route.abort("blockedbyclient")
                return
        # Redirect limit hit. Nothing failed check(), but Playwright has no
        # closer abort reason, so this reuses "blockedbyclient".
        route.abort("blockedbyclient")

    return _handle


_WS_TO_HTTP_SCHEME = {"ws": "http", "wss": "https"}


def make_websocket_route_handler(check: Callable[[str], None] = assert_safe_url):
    """Playwright WebSocket route handler enforcing `check` on the handshake URL.

    page.route never sees WebSocket connections -- Playwright routes them only
    through the separate page.route_web_socket API -- so without this a
    rendered page's `new WebSocket("ws://<internal host>")` dials out unvetted.
    ws/wss are checked as their http/https equivalents (same host, port and
    handshake), since `check` only accepts http(s).
    """

    def _handle(ws) -> None:
        parsed = urlparse(ws.url)
        http_url = parsed._replace(scheme=_WS_TO_HTTP_SCHEME.get(parsed.scheme, parsed.scheme)).geturl()
        try:
            check(http_url)
        except UnsafeUrlError:
            # Returning without connect_to_server leaves the socket mocked:
            # Playwright never dials the server, and page messages are dropped
            # (no on_message handler, not connected). Don't call ws.close()
            # here -- it awaits "closePage", which Playwright can't process
            # until the page side is opened after this handler returns, so it
            # deadlocks the sync API.
            logger.info("Browser guard: blocked WebSocket to %s", ws.url)
            return
        # Like route.fetch for documents, connect_to_server re-resolves the
        # host, so a DNS-rebinding window between check and connect remains.
        ws.connect_to_server()

    return _handle


def install_ssrf_guard(page, check: Callable[[str], None] = assert_safe_url) -> None:
    """Attaches Playwright route handlers (see `make_route_handler` and
    `make_websocket_route_handler`) that SSRF-validate every request and
    WebSocket the page opens, walking redirect chains hop-by-hop itself since
    Chromium follows 3xx redirects unrouted."""
    page.route("**/*", make_route_handler(check))
    page.route_web_socket(re.compile(".*"), make_websocket_route_handler(check))
