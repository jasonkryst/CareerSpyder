"""Pinned egress proxy for Chromium (#327).

Every test runs on loopback sockets only: the resolver is faked and the dial
is redirected to a local upstream, so nothing leaves the machine.
"""
import socket
import threading

import pytest

from app.security import egress_proxy
from app.security.ssrf_guard import UNSAFE_URL_MESSAGE, UnsafeUrlError

PUBLIC_IP = "93.184.216.34"


class Upstream:
    """A loopback server that records what it receives and replies."""

    def __init__(self, reply: bytes = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
        self.reply = reply
        self.received = b""
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(2)
                try:
                    data = conn.recv(65536)
                    self.received += data
                    if self.reply:
                        conn.sendall(self.reply)
                    else:  # echo mode, for CONNECT tunnels
                        while data:
                            conn.sendall(data)
                            data = conn.recv(65536)
                except OSError:
                    pass

    def close(self):
        self.sock.close()


@pytest.fixture
def upstream():
    u = Upstream()
    yield u
    u.close()


def _proxy(upstream, answers):
    """A proxy whose resolver returns `answers[host]` (an IP, or an exception)
    and whose dial records the address and connects to `upstream`."""
    dialed: list[tuple[str, int]] = []
    resolved: list[str] = []

    def resolve(host, port):
        resolved.append(host)
        answer = answers[host]
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer

    def dial(addr, timeout):
        dialed.append(addr)
        return socket.create_connection(("127.0.0.1", upstream.port), timeout)

    proxy = egress_proxy.EgressProxy(resolve=resolve, dial=dial)
    return proxy, dialed, resolved


def _send(proxy, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(data)
        chunks = []
        while True:
            try:
                chunk = s.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)


def test_proxy_listens_on_loopback_only():
    with egress_proxy.EgressProxy() as proxy:
        assert proxy.url == f"http://127.0.0.1:{proxy.port}"
        assert proxy._server.getsockname()[0] == "127.0.0.1"


def test_connect_dials_exactly_the_vetted_ip(upstream):
    upstream.reply = b""  # echo
    proxy, dialed, _ = _proxy(upstream, {"jobs.example.com": PUBLIC_IP})
    with proxy, socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(b"CONNECT jobs.example.com:443 HTTP/1.1\r\nHost: jobs.example.com:443\r\n\r\n")
        head = s.recv(4096)
        assert head.startswith(b"HTTP/1.1 200")
        s.sendall(b"tunnelled bytes")
        assert s.recv(4096) == b"tunnelled bytes"
    assert dialed == [(PUBLIC_IP, 443)]


def test_connect_to_a_private_answer_is_refused_without_dialing(upstream):
    proxy, dialed, _ = _proxy(upstream, {"rebind.example": UnsafeUrlError(UNSAFE_URL_MESSAGE)})
    with proxy:
        resp = _send(proxy, b"CONNECT rebind.example:443 HTTP/1.1\r\n\r\n")
    assert resp.startswith(b"HTTP/1.1 403")
    assert dialed == []


def test_each_connection_is_resolved_and_vetted_again(upstream):
    # A rebinding name: public on the first lookup, internal on the next.
    answers = iter([PUBLIC_IP, UnsafeUrlError(UNSAFE_URL_MESSAGE)])

    def next_answer():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    proxy, dialed, resolved = _proxy(upstream, {"flip.example": next_answer})
    with proxy:
        first = _send(proxy, b"GET http://flip.example/ HTTP/1.1\r\nHost: flip.example\r\n\r\n")
        second = _send(proxy, b"GET http://flip.example/ HTTP/1.1\r\nHost: flip.example\r\n\r\n")
    assert first.startswith(b"HTTP/1.1 200")
    assert second.startswith(b"HTTP/1.1 403")
    assert resolved == ["flip.example", "flip.example"]
    assert dialed == [(PUBLIC_IP, 80)]


@pytest.mark.parametrize("target", [
    "127.0.0.1:8080", "[::1]:443", "169.254.169.254:80", "10.0.0.5:443", "192.168.1.1:443",
    "[::ffff:127.0.0.1]:443",
])
def test_internal_literals_are_refused_by_the_real_resolver(target):
    with egress_proxy.EgressProxy() as proxy:
        resp = _send(proxy, f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
    assert resp.startswith(b"HTTP/1.1 403")


def test_real_resolver_refuses_a_name_with_any_internal_answer(monkeypatch):
    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *a, **k):
        if host != "mixed.example":  # the test's own loopback dial
            return real_getaddrinfo(host, port, *a, **k)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port or 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port or 0))]
    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with egress_proxy.EgressProxy() as proxy:
        resp = _send(proxy, b"CONNECT mixed.example:443 HTTP/1.1\r\n\r\n")
    assert resp.startswith(b"HTTP/1.1 403")


def test_plain_http_is_forwarded_in_origin_form_with_connection_close(upstream):
    proxy, dialed, _ = _proxy(upstream, {"jobs.example.com": PUBLIC_IP})
    with proxy:
        resp = _send(proxy, (
            b"GET http://jobs.example.com:8080/careers?q=1 HTTP/1.1\r\n"
            b"Host: jobs.example.com:8080\r\nProxy-Connection: keep-alive\r\n"
            b"Proxy-Authorization: Basic eA==\r\nConnection: keep-alive\r\nAccept: */*\r\n\r\n"
        ))
    assert resp.endswith(b"ok")
    assert dialed == [(PUBLIC_IP, 8080)]
    sent = upstream.received.decode()
    assert sent.startswith("GET /careers?q=1 HTTP/1.1\r\n")
    assert "Proxy-Connection" not in sent and "Proxy-Authorization" not in sent
    assert "Connection: close\r\n" in sent
    assert "Accept: */*" in sent


def test_plain_http_request_body_is_forwarded(upstream):
    proxy, _, _ = _proxy(upstream, {"jobs.example.com": PUBLIC_IP})
    with proxy:
        _send(proxy, (
            b"POST http://jobs.example.com/api HTTP/1.1\r\nHost: jobs.example.com\r\n"
            b"Content-Length: 5\r\n\r\nhello"
        ))
    assert upstream.received.endswith(b"\r\n\r\nhello")


def test_plain_http_to_an_internal_host_is_refused(upstream):
    proxy, dialed, _ = _proxy(upstream, {"intranet": UnsafeUrlError(UNSAFE_URL_MESSAGE)})
    with proxy:
        resp = _send(proxy, b"GET http://intranet/ HTTP/1.1\r\nHost: intranet\r\n\r\n")
    assert resp.startswith(b"HTTP/1.1 403")
    assert dialed == []


@pytest.mark.parametrize("request_bytes", [
    b"GET / HTTP/1.1\r\nHost: x\r\n\r\n",                      # not a proxy request
    b"GET ftp://files.example/x HTTP/1.1\r\n\r\n",              # non-http scheme
    b"GET https://jobs.example.com/ HTTP/1.1\r\n\r\n",          # https must use CONNECT
    b"CONNECT jobs.example.com HTTP/1.1\r\n\r\n",               # no port
    b"CONNECT jobs.example.com:99999 HTTP/1.1\r\n\r\n",         # bad port
    b"CONNECT :443 HTTP/1.1\r\n\r\n",                           # no host
    b"garbage\r\n\r\n",
])
def test_malformed_requests_get_400_without_dialing(upstream, request_bytes):
    proxy, dialed, _ = _proxy(upstream, {"jobs.example.com": PUBLIC_IP, "files.example": PUBLIC_IP})
    with proxy:
        resp = _send(proxy, request_bytes)
    assert resp.startswith(b"HTTP/1.1 400")
    assert dialed == []


def test_oversized_request_head_is_rejected(upstream):
    proxy, dialed, _ = _proxy(upstream, {"jobs.example.com": PUBLIC_IP})
    with proxy:
        resp = _send(proxy, b"GET http://jobs.example.com/ HTTP/1.1\r\nX: " + b"a" * 70000 + b"\r\n\r\n")
    assert resp.startswith(b"HTTP/1.1 431")
    assert dialed == []


def test_unreachable_upstream_gets_502(upstream):
    def resolve(host, port):
        return PUBLIC_IP

    def dial(addr, timeout):
        raise ConnectionRefusedError

    with egress_proxy.EgressProxy(resolve=resolve, dial=dial) as proxy:
        resp = _send(proxy, b"CONNECT jobs.example.com:443 HTTP/1.1\r\n\r\n")
    assert resp.startswith(b"HTTP/1.1 502")


def test_stopping_the_proxy_closes_its_listener():
    with egress_proxy.EgressProxy() as proxy:
        port = proxy.port
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
