from __future__ import annotations

import select
import socket
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Literal

RawHTTPStallScenario = Literal[
    "accepted_no_headers",
    "slow_body",
    "slow_headers",
]


@dataclass
class RawHTTPStallServer:
    """One-request raw HTTP peer for absolute-deadline transport tests."""

    scenario: RawHTTPStallScenario
    drip_interval_seconds: float = 0.04
    request_received: threading.Event = field(default_factory=threading.Event, init=False)
    peer_disconnected: threading.Event = field(default_factory=threading.Event, init=False)
    _completed: threading.Event = field(default_factory=threading.Event, init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _errors: list[BaseException] = field(default_factory=list, init=False)
    _listener: socket.socket | None = field(default=None, init=False)
    _connection: socket.socket | None = field(default=None, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _port: int | None = field(default=None, init=False)

    def __enter__(self) -> RawHTTPStallServer:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(0.1)
        except BaseException:
            listener.close()
            raise
        self._listener = listener
        self._port = int(listener.getsockname()[1])
        self._thread = threading.Thread(
            target=self._serve_one,
            name=f"raw-http-stall-{self.scenario}",
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False

    def url(self, path: str) -> str:
        if self._port is None or not path.startswith("/"):
            raise AssertionError("raw HTTP stall server is not running")
        return f"http://127.0.0.1:{self._port}{path}"

    def wait_for_request(self, timeout_seconds: float = 2.0) -> bool:
        return self.request_received.wait(timeout_seconds)

    def wait_for_peer_disconnect(self, timeout_seconds: float = 2.0) -> bool:
        return self.peer_disconnected.wait(timeout_seconds)

    def assert_clean(self) -> None:
        if self._errors:
            raise AssertionError("raw HTTP stall peer failed") from self._errors[0]
        if not self._completed.is_set():
            raise AssertionError("raw HTTP stall peer did not stop")

    def close(self) -> None:
        self._stop.set()
        connection = self._connection
        if connection is not None:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                connection.close()
        listener = self._listener
        if listener is not None:
            with suppress(OSError):
                listener.close()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)

    def _serve_one(self) -> None:
        try:
            connection = self._accept()
            if connection is None:
                return
            self._connection = connection
            with connection:
                self._read_request(connection)
                self.request_received.set()
                if self.scenario == "accepted_no_headers":
                    self._monitor_disconnect(connection)
                elif self.scenario == "slow_headers":
                    self._drip(
                        connection,
                        (
                            b"HTTP/1.1 200 OK\r\n"
                            b"Content-Type: application/json\r\n"
                            b"Content-Length: 2\r\n"
                            b"Connection: close\r\n\r\n"
                        ),
                    )
                elif self.scenario == "slow_body":
                    connection.sendall(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Type: application/json\r\n"
                        b"Content-Length: 1000000\r\n"
                        b"Connection: close\r\n\r\n"
                    )
                    self._drip(connection, b"{" + (b" " * 4096))
                else:  # pragma: no cover - the Literal is enforced by callers.
                    raise AssertionError(f"unsupported raw HTTP stall scenario: {self.scenario}")
        except BaseException as exc:
            if not self._stop.is_set() and not isinstance(
                exc,
                (BrokenPipeError, ConnectionResetError),
            ):
                self._errors.append(exc)
            elif isinstance(exc, (BrokenPipeError, ConnectionResetError)):
                self.peer_disconnected.set()
        finally:
            self._connection = None
            self._completed.set()

    def _accept(self) -> socket.socket | None:
        listener = self._listener
        if listener is None:
            return None
        while not self._stop.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._stop.is_set():
                    return None
                raise
            connection.setblocking(True)
            return connection
        return None

    def _read_request(self, connection: socket.socket) -> None:
        request = bytearray()
        while b"\r\n\r\n" not in request:
            chunk = self._receive_when_readable(connection)
            if not chunk:
                raise ConnectionResetError("HTTP peer closed before request headers")
            request.extend(chunk)
            if len(request) > 1024 * 1024:
                raise AssertionError("test request headers exceeded fixture limit")
        raw_headers, raw_body = bytes(request).split(b"\r\n\r\n", 1)
        content_length = 0
        for raw_line in raw_headers.split(b"\r\n")[1:]:
            name, separator, value = raw_line.partition(b":")
            if separator and name.strip().lower() == b"content-length":
                content_length = int(value.strip())
        remaining = content_length - len(raw_body)
        while remaining > 0:
            chunk = self._receive_when_readable(connection)
            if not chunk:
                raise ConnectionResetError("HTTP peer closed before request body")
            remaining -= len(chunk)

    def _receive_when_readable(self, connection: socket.socket) -> bytes:
        while not self._stop.is_set():
            readable, _, _ = select.select((connection,), (), (), 0.05)
            if readable:
                return connection.recv(65536)
        return b""

    def _drip(self, connection: socket.socket, content: bytes) -> None:
        for byte in content:
            if self._stop.is_set():
                return
            if self._connection_was_closed(connection):
                self.peer_disconnected.set()
                return
            try:
                connection.sendall(bytes((byte,)))
            except BrokenPipeError, ConnectionResetError:
                self.peer_disconnected.set()
                return
            self._stop.wait(self.drip_interval_seconds)
        self._monitor_disconnect(connection)

    def _monitor_disconnect(self, connection: socket.socket) -> None:
        while not self._stop.is_set():
            if self._connection_was_closed(connection):
                self.peer_disconnected.set()
                return
            self._stop.wait(0.02)

    @staticmethod
    def _connection_was_closed(connection: socket.socket) -> bool:
        readable, _, _ = select.select((connection,), (), (), 0.0)
        if not readable:
            return False
        try:
            return connection.recv(1, socket.MSG_PEEK) == b""
        except ConnectionResetError, OSError:
            return True


__all__ = ("RawHTTPStallScenario", "RawHTTPStallServer")
