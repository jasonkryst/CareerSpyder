"""Response-size cap and wall-clock deadline on SSRF-guarded fetches (#328).

These drive the real requests/urllib3 stack against a throwaway server on
127.0.0.1. DNS is faked to a public address so the guard allows the URL, and
the pinned dial is redirected to the local server -- no live network.
"""
import gzip
import socket
import threading
import time

import pytest
import requests

from app.security import ssrf_guard
from app.security.ssrf_guard import (
    ResponseDeadlineError,
    ResponseTooLargeError,
    cap_html,
    safe_get,
    safe_head,
)


class _Server:
    """Accepts one connection at a time and runs `handler(conn)` on it."""

    def __init__(self, handler):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.handler = handler
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            try:
                conn.recv(65536)
                self.handler(conn, self.stop)
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self.stop.set()
        self.sock.close()
        self.thread.join(timeout=2)


@pytest.fixture
def serve(monkeypatch):
    servers = []

    def _start(handler):
        server = _Server(handler)
        servers.append(server)
        monkeypatch.setattr(
            socket, "getaddrinfo",
            lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))],
        )

        def to_local(address, timeout=None, *args, **kwargs):
            # urllib3's own create_connection would re-resolve through the
            # faked getaddrinfo, so dial loopback with a bare socket instead.
            assert address[0] == "93.184.216.34"  # still dials the pinned, validated IP
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout if isinstance(timeout, (int, float)) else 5)
            sock.connect(("127.0.0.1", server.port))
            return sock

        monkeypatch.setattr(ssrf_guard._u3conn, "create_connection", to_local)
        return server

    yield _start
    for s in servers:
        s.close()


def _respond(body: bytes, *, headers: str = "", status: str = "200 OK"):
    def handler(conn, _stop):
        conn.sendall(
            f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n{headers}Connection: close\r\n\r\n".encode()
            + body
        )
    return handler


def test_small_response_body_is_readable(serve):
    serve(_respond(b'{"ok": true}', headers="Content-Type: application/json\r\n"))
    resp = safe_get("http://example.test/")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert resp.text == '{"ok": true}'


def test_body_over_the_cap_is_rejected(serve):
    serve(_respond(b"x" * 5000))
    with pytest.raises(ResponseTooLargeError):
        safe_get("http://example.test/", max_bytes=1000)


def test_body_exactly_at_the_cap_is_allowed(serve):
    serve(_respond(b"x" * 1000))
    assert len(safe_get("http://example.test/", max_bytes=1000).content) == 1000


def test_too_large_is_a_requests_exception():
    # Adapters, the URL checker and the orchestrator already handle
    # RequestException; the new errors must slot into that.
    assert issubclass(ResponseTooLargeError, requests.RequestException)
    assert issubclass(ResponseDeadlineError, requests.Timeout)


def test_cap_counts_decompressed_bytes_so_a_gzip_bomb_is_rejected(serve):
    bomb = gzip.compress(b"\0" * (5 * 1024 * 1024))
    assert len(bomb) < 10_000
    serve(_respond(bomb, headers="Content-Encoding: gzip\r\n"))
    with pytest.raises(ResponseTooLargeError):
        safe_get("http://example.test/", max_bytes=1024 * 1024)


def test_cap_applies_without_a_content_length(serve):
    def chunked_forever(conn, stop):
        conn.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        chunk = b"y" * 4096
        while not stop.is_set():
            conn.sendall(b"%x\r\n%s\r\n" % (len(chunk), chunk))

    serve(chunked_forever)
    with pytest.raises(ResponseTooLargeError):
        safe_get("http://example.test/", max_bytes=100_000)


def test_slow_drip_body_hits_the_total_deadline(serve):
    def drip(conn, stop):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
        while not stop.is_set():
            conn.sendall(b"a")
            time.sleep(0.1)  # always inside the per-read timeout

    serve(drip)
    started = time.monotonic()
    with pytest.raises(ResponseDeadlineError):
        safe_get("http://example.test/", timeout=5, deadline=1.0)
    assert time.monotonic() - started < 4


def test_slow_drip_headers_hit_the_total_deadline(serve):
    def drip_headers(conn, stop):
        conn.sendall(b"HTTP/1.1 200 OK\r\n")
        while not stop.is_set():
            conn.sendall(b"X-Pad: a\r\n")
            time.sleep(0.1)

    serve(drip_headers)
    started = time.monotonic()
    with pytest.raises(ResponseDeadlineError):
        safe_get("http://example.test/", timeout=5, deadline=1.0)
    assert time.monotonic() - started < 4


def test_deadline_does_not_fire_after_a_fast_response(serve):
    serve(_respond(b"done"))
    resp = safe_get("http://example.test/", deadline=0.5)
    time.sleep(0.8)  # the watchdog timer must have been cancelled, not left armed
    assert resp.text == "done"


def test_head_requests_still_work(serve):
    def head_ok(conn, _stop):
        conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 12345\r\nConnection: close\r\n\r\n")

    serve(head_ok)
    assert safe_head("http://example.test/").status_code == 404


def test_default_cap_and_deadline_are_bounded():
    assert 1024 * 1024 <= ssrf_guard.MAX_RESPONSE_BYTES <= 50 * 1024 * 1024
    assert 10 <= ssrf_guard.TOTAL_DEADLINE_S <= 300


def test_cap_html_passes_small_documents_through():
    assert cap_html("<html>ok</html>") == "<html>ok</html>"


def test_cap_html_rejects_oversized_rendered_documents():
    with pytest.raises(ResponseTooLargeError):
        cap_html("x" * (ssrf_guard.MAX_RESPONSE_BYTES + 1))


def test_cap_html_counts_utf8_bytes_not_characters():
    two_byte = "é" * (ssrf_guard.MAX_RESPONSE_BYTES // 2 + 1)
    with pytest.raises(ResponseTooLargeError):
        cap_html(two_byte)


# --- rendered (Playwright) pages ---------------------------------------------

def _fake_playwright(content: str):
    from unittest.mock import MagicMock
    p = MagicMock()
    page = p.chromium.launch.return_value.new_page.return_value
    page.evaluate.return_value = "Mozilla/5.0 HeadlessChrome/140"
    page.content.return_value = content
    cm = MagicMock()
    cm.__enter__.return_value = p
    cm.__exit__.return_value = False
    return cm, p


def test_render_html_rejects_an_oversized_rendered_page(monkeypatch):
    from app.adapters import browser
    cm, _ = _fake_playwright("x" * (ssrf_guard.MAX_RESPONSE_BYTES + 10))
    monkeypatch.setattr(browser, "sync_playwright", lambda: cm)
    monkeypatch.setattr(browser, "assert_safe_url", lambda url: None)
    with pytest.raises(ResponseTooLargeError):
        browser.render_html("https://example.test/")


def test_render_html_returns_a_normal_page(monkeypatch):
    from app.adapters import browser
    cm, _ = _fake_playwright("<html>jobs</html>")
    monkeypatch.setattr(browser, "sync_playwright", lambda: cm)
    monkeypatch.setattr(browser, "assert_safe_url", lambda url: None)
    assert browser.render_html("https://example.test/") == "<html>jobs</html>"


def test_infor_pages_are_capped(monkeypatch):
    from app.adapters import infor
    huge = "x" * (ssrf_guard.MAX_RESPONSE_BYTES + 10)
    pages = infor._capped_pages(iter(["<div>ok</div>", huge]))
    assert next(pages) == "<div>ok</div>"
    with pytest.raises(ResponseTooLargeError):
        next(pages)
