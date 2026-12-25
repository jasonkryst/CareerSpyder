"""A loopback forward proxy that pins Chromium's connections to vetted IPs (#327).

The Playwright route handler (``ssrf_guard.make_route_handler``) checks each
URL, but Chromium then resolves the host *again* on its own to connect, so a
DNS-rebinding name could answer "public" to the check and "internal" to the
browser. With every launch pointed at this proxy, Chromium never resolves a
name itself: it hands the hostname to the proxy, which resolves it once with
``ssrf_guard._resolve_public_ip`` (refusing the lot if any answer is
internal) and dials exactly that IP. TLS stays end to end; the proxy only
sees CONNECT host:port.

One proxy runs per browser launch, bound to 127.0.0.1 on a random port, and
stops when the browser does. Plain-HTTP requests are forwarded one per
connection (``Connection: close`` upstream) so a keep-alive connection can't
carry a second request to a different host past the check.
"""
import logging
import selectors
import socket
import threading
from collections.abc import Callable
from typing import Self, cast
from urllib.parse import urlsplit

from app.security.ssrf_guard import UnsafeUrlError, _resolve_public_ip

logger = logging.getLogger(__name__)

MAX_HEAD_BYTES = 64 * 1024
IDLE_TIMEOUT_S = 30.0
_CONNECT_TIMEOUT_S = 15.0
_HOP_BY_HOP = {"proxy-connection", "proxy-authorization", "connection", "keep-alive"}

Resolver = Callable[[str, int], str]
Dialer = Callable[[tuple[str, int], float], socket.socket]


def _default_dial(addr: tuple[str, int], timeout: float) -> socket.socket:
    return socket.create_connection(addr, timeout)


class _BadRequest(Exception):
    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


def _split_host_port(authority: str, default_port: int | None) -> tuple[str, int]:
    if authority.startswith("["):
        host, sep, rest = authority[1:].partition("]")
        if not sep:
            raise _BadRequest("400 Bad Request")
        port_text = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port_text = authority.rpartition(":") if ":" in authority else (authority, "", "")
    if not port_text:
        if default_port is None:
            raise _BadRequest("400 Bad Request")
        port = default_port
    else:
        if not port_text.isdigit():
            raise _BadRequest("400 Bad Request")
        port = int(port_text)
    if not host or not 0 < port < 65536:
        raise _BadRequest("400 Bad Request")
    return host, port


class EgressProxy:
    """Context manager: ``with EgressProxy() as proxy: launch(proxy=proxy.url)``."""

    def __init__(self, *, resolve: Resolver | None = None, dial: Dialer | None = None,
                 idle_timeout: float = IDLE_TIMEOUT_S):
        self._resolve = resolve or _resolve_public_ip
        self._dial = dial or _default_dial
        self._idle_timeout = idle_timeout
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(64)
        self.port: int = self._server.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._open: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._stopped = threading.Event()

    def __enter__(self) -> Self:
        threading.Thread(target=self._accept_loop, name="egress-proxy", daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._stopped.set()
        # On Linux, close() alone doesn't wake a thread blocked in accept(),
        # and the socket keeps listening until it returns; shutdown() does.
        try:
            self._server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._server.close()
        with self._lock:
            for sock in list(self._open):
                _close(sock)
            self._open.clear()

    # -- plumbing ----------------------------------------------------------

    def _track(self, sock: socket.socket) -> None:
        with self._lock:
            if self._stopped.is_set():
                _close(sock)
                raise OSError("proxy stopped")
            self._open.add(sock)

    def _untrack(self, *socks: socket.socket) -> None:
        with self._lock:
            for sock in socks:
                self._open.discard(sock)
        for sock in socks:
            _close(sock)

    def _accept_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    # -- one client connection --------------------------------------------

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            self._track(client)
            client.settimeout(self._idle_timeout)
            head, rest = self._read_head(client)
            method, target, version, headers = self._parse_head(head)
            if method == "CONNECT":
                host, port = _split_host_port(target, None)
                upstream = self._open_upstream(host, port)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
            else:
                parts = urlsplit(target)
                if parts.scheme != "http" or not parts.netloc:
                    raise _BadRequest("400 Bad Request")
                host, port = _split_host_port(parts.netloc.rpartition("@")[2], 80)
                upstream = self._open_upstream(host, port)
                path = parts.path or "/"
                if parts.query:
                    path += "?" + parts.query
                lines = [f"{method} {path} {version}"]
                lines += [f"{k}: {v}" for k, v in headers if k.lower() not in _HOP_BY_HOP]
                lines.append("Connection: close")
                upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + rest)
            self._pipe(client, upstream)
        except _BadRequest as exc:
            _reply(client, exc.status)
        except OSError:
            pass
        finally:
            self._untrack(*(s for s in (client, upstream) if s is not None))

    def _read_head(self, client: socket.socket) -> tuple[bytes, bytes]:
        buf = b""
        while b"\r\n\r\n" not in buf:
            if len(buf) > MAX_HEAD_BYTES:
                raise _BadRequest("431 Request Header Fields Too Large")
            chunk = client.recv(65536)
            if not chunk:
                raise OSError("client closed before sending a request")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        if len(head) > MAX_HEAD_BYTES:
            raise _BadRequest("431 Request Header Fields Too Large")
        return head, rest

    @staticmethod
    def _parse_head(head: bytes) -> tuple[str, str, str, list[tuple[str, str]]]:
        try:
            text = head.decode("latin-1")
            request_line, *header_lines = text.split("\r\n")
            method, target, version = request_line.split(" ")
        except ValueError as exc:
            raise _BadRequest("400 Bad Request") from exc
        if not version.startswith("HTTP/1."):
            raise _BadRequest("400 Bad Request")
        headers = []
        for line in header_lines:
            name, sep, value = line.partition(":")
            if not sep or not name.strip():
                raise _BadRequest("400 Bad Request")
            headers.append((name.strip(), value.strip()))
        return method.upper(), target, version, headers

    def _open_upstream(self, host: str, port: int) -> socket.socket:
        try:
            ip = self._resolve(host, port)
        except UnsafeUrlError:
            logger.info("Egress proxy refused %s:%d", host, port)
            raise _BadRequest("403 Forbidden") from None
        try:
            upstream = self._dial((ip, port), _CONNECT_TIMEOUT_S)
        except OSError:
            raise _BadRequest("502 Bad Gateway") from None
        self._track(upstream)
        upstream.settimeout(self._idle_timeout)
        return upstream

    def _pipe(self, client: socket.socket, upstream: socket.socket) -> None:
        peer = {client: upstream, upstream: client}
        open_reads = {client, upstream}
        with selectors.DefaultSelector() as sel:
            for sock in open_reads:
                sel.register(sock, selectors.EVENT_READ)
            while open_reads and not self._stopped.is_set():
                events = sel.select(timeout=self._idle_timeout)
                if not events:
                    return  # idle too long
                for key, _ in events:
                    src = cast(socket.socket, key.fileobj)
                    try:
                        data = src.recv(65536)
                    except OSError:
                        return
                    if data:
                        peer[src].sendall(data)
                        continue
                    sel.unregister(src)
                    open_reads.discard(src)
                    try:
                        peer[src].shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    if src is upstream:
                        return  # the response is complete; the client is done too


def _reply(client: socket.socket, status: str) -> None:
    body = status.encode()
    try:
        client.sendall(
            f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n".encode() + body
        )
    except OSError:
        pass


def _close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        pass
