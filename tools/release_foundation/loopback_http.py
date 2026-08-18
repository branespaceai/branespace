"""Process-isolated, absolute-deadline HTTP JSON capture for numeric loopback."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

MAX_HEADER_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_TIMEOUT_SECONDS = 300.0
ALLOWED_ENDPOINTS = frozenset(("/api/ps", "/api/show", "/api/tags", "/api/version"))


@dataclass(frozen=True, slots=True)
class LoopbackJsonCapture:
    value: object
    raw_sha256: str


class _WorkerError(RuntimeError):
    pass


class _SocketReader:
    def __init__(self, connection: socket.socket, *, deadline: float, initial: bytes = b""):
        self.connection = connection
        self.deadline = deadline
        self.buffer = bytearray(initial)

    def until(self, delimiter: bytes, *, maximum: int) -> bytes:
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                end = index + len(delimiter)
                result = bytes(self.buffer[:end])
                del self.buffer[:end]
                return result
            if len(self.buffer) >= maximum:
                raise _WorkerError("HTTP field exceeds its bound")
            self.buffer.extend(self._receive(min(64 * 1024, maximum - len(self.buffer))))

    def exact(self, size: int) -> bytes:
        while len(self.buffer) < size:
            self.buffer.extend(self._receive(min(64 * 1024, size - len(self.buffer))))
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result

    def to_eof(self, *, maximum: int) -> bytes:
        result = bytearray(self.buffer)
        self.buffer.clear()
        while True:
            if len(result) > maximum:
                raise _WorkerError("HTTP body exceeds its bound")
            remaining = _remaining(self.deadline)
            self.connection.settimeout(remaining)
            try:
                chunk = self.connection.recv(min(64 * 1024, maximum + 1 - len(result)))
            except (OSError, TimeoutError) as exc:
                raise _WorkerError("HTTP body did not complete") from exc
            if not chunk:
                return bytes(result)
            result.extend(chunk)

    def require_eof(self) -> None:
        """Reject undeclared bytes and require close within the absolute deadline."""

        if self.buffer:
            raise _WorkerError("HTTP response has undeclared trailing bytes")
        self.connection.settimeout(_remaining(self.deadline))
        try:
            trailing = self.connection.recv(1)
        except (OSError, TimeoutError) as exc:
            raise _WorkerError("HTTP response framing did not terminate") from exc
        if trailing:
            raise _WorkerError("HTTP response has undeclared trailing bytes")

    def _receive(self, maximum: int) -> bytes:
        if maximum <= 0:
            raise _WorkerError("HTTP capture bound was exhausted")
        self.connection.settimeout(_remaining(self.deadline))
        try:
            chunk = self.connection.recv(maximum)
        except (OSError, TimeoutError) as exc:
            raise _WorkerError("HTTP response did not complete") from exc
        if not chunk:
            raise _WorkerError("HTTP peer closed a partial response")
        return chunk


def request_loopback_json(
    base_url: str,
    endpoint: str,
    *,
    payload: dict[str, object] | None = None,
    timeout_seconds: float,
    maximum_bytes: int = MAX_RESPONSE_BYTES,
) -> LoopbackJsonCapture:
    """Run one raw HTTP exchange in a reaped helper with no proxy or redirect path."""

    from tools.release_foundation.errors import ReleaseValidationError
    from tools.release_foundation.process import run_captured_process_bytes
    from tools.release_foundation.trusted_tools import sanitized_release_environment

    host, port = _parse_loopback_root(base_url)
    try:
        _validate_endpoint(endpoint)
        _validate_request_payload(endpoint, payload)
    except _WorkerError as exc:
        raise ReleaseValidationError("loopback HTTP request is invalid") from exc
    if not 0 < timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ReleaseValidationError("loopback HTTP timeout is invalid")
    if not 0 < maximum_bytes <= MAX_RESPONSE_BYTES:
        raise ReleaseValidationError("loopback HTTP response bound is invalid")
    try:
        request_bytes = b"" if payload is None else _canonical_json(payload)
    except _WorkerError as exc:
        raise ReleaseValidationError("loopback HTTP request is invalid") from exc
    if len(request_bytes) > MAX_REQUEST_BYTES:
        raise ReleaseValidationError("loopback HTTP request is too large")
    deadline = time.monotonic() + timeout_seconds
    worker_payload = "-" if payload is None else base64.b64encode(request_bytes).decode("ascii")
    command = (
        sys.executable,
        "-I",
        "-B",
        str(Path(__file__).resolve()),
        "--worker",
        "--parent-pid",
        str(os.getpid()),
        "--host",
        host,
        "--port",
        str(port),
        "--endpoint",
        endpoint,
        "--deadline",
        repr(deadline),
        "--maximum-bytes",
        str(maximum_bytes),
        "--payload-base64",
        worker_payload,
    )
    raw = run_captured_process_bytes(
        command,
        cwd=Path(__file__).resolve().parent,
        environment=sanitized_release_environment(),
        timeout_seconds=timeout_seconds,
        label="loopback HTTP request",
        maximum_bytes=maximum_bytes,
    )
    try:
        value = _strict_json(raw)
    except _WorkerError as exc:
        raise ReleaseValidationError("loopback HTTP response is not strict JSON") from exc
    return LoopbackJsonCapture(
        value=value,
        raw_sha256=f"sha256:{hashlib.sha256(raw).hexdigest()}",
    )


def _worker(args: argparse.Namespace) -> int:
    parent_pid = int(args.parent_pid)
    deadline = float(args.deadline)
    maximum_bytes = int(args.maximum_bytes)
    port = int(args.port)
    if (
        parent_pid <= 1
        or os.getppid() != parent_pid
        or args.host != "127.0.0.1"
        or not 1 <= port <= 65535
        or not 0 < maximum_bytes <= MAX_RESPONSE_BYTES
        or not time.monotonic() < deadline <= time.monotonic() + MAX_TIMEOUT_SECONDS
    ):
        raise _WorkerError("worker authority is invalid")
    _validate_endpoint(args.endpoint)
    if args.payload_base64 == "-":
        method = "GET"
        body = b""
        payload = None
    else:
        method = "POST"
        try:
            body = base64.b64decode(args.payload_base64, validate=True)
        except ValueError as exc:
            raise _WorkerError("request body framing is invalid") from exc
        if len(body) > MAX_REQUEST_BYTES:
            raise _WorkerError("request body is too large")
        payload = _strict_json(body)
        if _canonical_json(payload) != body:
            raise _WorkerError("request body is not canonical JSON")
    _validate_request_payload(args.endpoint, payload)
    stop = threading.Event()
    monitor = threading.Thread(
        target=_monitor_parent,
        args=(parent_pid, stop),
        name="branespace-loopback-parent-monitor",
        daemon=True,
    )
    monitor.start()
    try:
        response = _raw_request(
            host=args.host,
            port=port,
            endpoint=args.endpoint,
            method=method,
            body=body,
            deadline=deadline,
            maximum_bytes=maximum_bytes,
        )
        sys.stdout.buffer.write(response)
        sys.stdout.buffer.flush()
        return 0
    finally:
        stop.set()
        monitor.join(timeout=0.2)


def _raw_request(
    *,
    host: str,
    port: int,
    endpoint: str,
    method: str,
    body: bytes,
    deadline: float,
    maximum_bytes: int,
) -> bytes:
    headers = [
        f"{method} {endpoint} HTTP/1.1",
        f"Host: {host}:{port}",
        "Accept: application/json",
        "Connection: close",
    ]
    if method == "POST":
        headers.extend(("Content-Type: application/json", f"Content-Length: {len(body)}"))
    request = ("\r\n".join(headers) + "\r\n\r\n").encode("ascii") + body
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        connection.settimeout(_remaining(deadline))
        connection.connect((host, port))
        connection.settimeout(_remaining(deadline))
        connection.sendall(request)
        reader = _SocketReader(connection, deadline=deadline)
        raw_headers = reader.until(b"\r\n\r\n", maximum=MAX_HEADER_BYTES)
        status, parsed_headers = _parse_headers(raw_headers)
        if status != 200:
            raise _WorkerError("HTTP redirects and non-success responses are forbidden")
        content_type = parsed_headers.get("content-type", "").split(";", 1)[0].strip()
        if content_type != "application/json":
            raise _WorkerError("HTTP response content type is invalid")
        transfer = parsed_headers.get("transfer-encoding")
        length = parsed_headers.get("content-length")
        if transfer is not None and length is not None:
            raise _WorkerError("HTTP response framing is ambiguous")
        if transfer is not None:
            if transfer.lower() != "chunked":
                raise _WorkerError("HTTP transfer encoding is unsupported")
            response = _read_chunked(reader, maximum=maximum_bytes)
            reader.require_eof()
            return response
        if length is not None:
            if re.fullmatch(r"0|[1-9][0-9]*", length) is None:
                raise _WorkerError("HTTP content length is invalid")
            size = int(length)
            if size > maximum_bytes:
                raise _WorkerError("HTTP body exceeds its bound")
            response = reader.exact(size)
            reader.require_eof()
            return response
        return reader.to_eof(maximum=maximum_bytes)
    except (OSError, TimeoutError) as exc:
        raise _WorkerError("loopback HTTP transport failed") from exc
    finally:
        connection.close()


def _parse_headers(raw: bytes) -> tuple[int, dict[str, str]]:
    if not raw.endswith(b"\r\n\r\n"):
        raise _WorkerError("HTTP headers are incomplete")
    lines = raw[:-4].split(b"\r\n")
    try:
        status_line = lines[0].decode("ascii")
    except (IndexError, UnicodeError) as exc:
        raise _WorkerError("HTTP status line is invalid") from exc
    match = re.fullmatch(r"HTTP/1\.[01] ([0-9]{3}) [\x20-\x7e]*", status_line)
    if match is None:
        raise _WorkerError("HTTP status line is invalid")
    headers: dict[str, str] = {}
    for raw_line in lines[1:]:
        if not raw_line or raw_line[:1] in {b" ", b"\t"}:
            raise _WorkerError("HTTP header line is invalid")
        name, separator, value = raw_line.partition(b":")
        try:
            key = name.decode("ascii").lower()
            text = value.decode("ascii").strip()
        except UnicodeError as exc:
            raise _WorkerError("HTTP header is not ASCII") from exc
        if (
            not separator
            or re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", key) is None
            or key in headers
            or "\r" in text
            or "\n" in text
        ):
            raise _WorkerError("HTTP header inventory is invalid")
        headers[key] = text
    return int(match.group(1)), headers


def _read_chunked(reader: _SocketReader, *, maximum: int) -> bytes:
    result = bytearray()
    while True:
        line = reader.until(b"\r\n", maximum=128)[:-2]
        if re.fullmatch(rb"0|[1-9A-Fa-f][0-9A-Fa-f]*", line) is None:
            raise _WorkerError("HTTP chunk size is invalid")
        size = int(line, 16)
        if size == 0:
            if reader.exact(2) != b"\r\n":
                raise _WorkerError("HTTP chunk trailer is invalid")
            return bytes(result)
        if len(result) + size > maximum:
            raise _WorkerError("HTTP body exceeds its bound")
        result.extend(reader.exact(size))
        if reader.exact(2) != b"\r\n":
            raise _WorkerError("HTTP chunk terminator is invalid")


def _monitor_parent(parent_pid: int, stop: threading.Event) -> None:
    while not stop.wait(0.02):
        if os.getppid() != parent_pid:
            os._exit(72)


def _parse_loopback_root(value: str) -> tuple[str, int]:
    from tools.release_foundation.errors import ReleaseValidationError

    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ReleaseValidationError("loopback HTTP root is invalid") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 1 <= port <= 65535
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or value != f"http://127.0.0.1:{port}"
    ):
        raise ReleaseValidationError("HTTP requests are restricted to a numeric loopback root")
    return "127.0.0.1", port


def _validate_endpoint(value: str) -> None:
    if type(value) is not str or value not in ALLOWED_ENDPOINTS:
        raise _WorkerError("HTTP endpoint is invalid")


def _validate_request_payload(endpoint: str, payload: object | None) -> None:
    if endpoint != "/api/show":
        if payload is not None:
            raise _WorkerError("HTTP GET endpoint received a body")
        return
    if type(payload) is not dict or set(payload) != {"model", "verbose"}:
        raise _WorkerError("Ollama show request envelope is invalid")
    model = payload["model"]
    if (
        type(model) is not str
        or not 1 <= len(model) <= 256
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in model)
        or payload["verbose"] is not False
    ):
        raise _WorkerError("Ollama show request fields are invalid")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _WorkerError("HTTP absolute deadline expired")
    return remaining


def _strict_json(raw: bytes) -> object:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise _WorkerError("HTTP response is not strict JSON") from exc


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise _WorkerError("HTTP request is not canonical JSON") from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--worker", action="store_true", required=True)
    parser.add_argument("--parent-pid", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--deadline", required=True)
    parser.add_argument("--maximum-bytes", required=True)
    parser.add_argument("--payload-base64", required=True)
    return parser


def _main() -> int:
    try:
        return _worker(_build_parser().parse_args())
    except OSError, ValueError, _WorkerError:
        return 2


if __name__ == "__main__":
    raise SystemExit(_main())


__all__ = ("LoopbackJsonCapture", "request_loopback_json")
