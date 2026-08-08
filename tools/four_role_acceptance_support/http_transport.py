"""Process-isolated absolute-deadline HTTP transport for the live acceptance gate."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MAX_HEADER_BYTES = 64 * 1024
MAX_REQUEST_BODY_BYTES = 512 * 1024
MAX_RESPONSE_BODY_BYTES = 8 * 1024 * 1024
MAX_TIMEOUT_SECONDS = 1_000.0
_INPUT_LIMIT = 1024 * 1024
_SCHEMA_ID = "branespace.four_role_http_transport.v1"
_HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
_FORBIDDEN_REQUEST_HEADERS = frozenset(
    ("connection", "content-length", "host", "transfer-encoding")
)


class _TransportError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class LocalHttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]


class _SocketReader:
    def __init__(self, connection: socket.socket, *, deadline: float) -> None:
        self.connection = connection
        self.deadline = deadline
        self.buffer = bytearray()

    def until(self, delimiter: bytes, *, maximum: int) -> bytes:
        while True:
            index = self.buffer.find(delimiter)
            if index >= 0:
                end = index + len(delimiter)
                result = bytes(self.buffer[:end])
                del self.buffer[:end]
                return result
            if len(self.buffer) >= maximum:
                raise _TransportError("HTTP field exceeded its bound")
            self.buffer.extend(self._receive(min(64 * 1024, maximum - len(self.buffer))))

    def exact(self, size: int) -> bytes:
        if size < 0:
            raise _TransportError("HTTP body length is invalid")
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
                raise _TransportError("HTTP body exceeded its bound")
            self.connection.settimeout(_remaining(self.deadline))
            try:
                chunk = self.connection.recv(min(64 * 1024, maximum + 1 - len(result)))
            except (OSError, TimeoutError) as exc:
                raise _TransportError("HTTP body did not complete") from exc
            if not chunk:
                return bytes(result)
            result.extend(chunk)

    def require_eof(self) -> None:
        if self.buffer:
            raise _TransportError("HTTP response had trailing bytes")
        self.connection.settimeout(_remaining(self.deadline))
        try:
            trailing = self.connection.recv(1)
        except (OSError, TimeoutError) as exc:
            raise _TransportError("HTTP response framing did not terminate") from exc
        if trailing:
            raise _TransportError("HTTP response had trailing bytes")

    def _receive(self, maximum: int) -> bytes:
        if maximum <= 0:
            raise _TransportError("HTTP capture bound was exhausted")
        self.connection.settimeout(_remaining(self.deadline))
        try:
            chunk = self.connection.recv(maximum)
        except (OSError, TimeoutError) as exc:
            raise _TransportError("HTTP response did not complete") from exc
        if not chunk:
            raise _TransportError("HTTP peer closed a partial response")
        return chunk


def request_local_http(
    method: str,
    url: str,
    *,
    body: bytes | None,
    headers: Mapping[str, str],
    timeout_seconds: float,
    maximum_body_bytes: int = MAX_RESPONSE_BODY_BYTES,
) -> LocalHttpResponse:
    """Execute one numeric-loopback request in a bounded, reaped helper process."""

    from tools.release_foundation.errors import ReleaseValidationError
    from tools.release_foundation.process import run_captured_process_bytes
    from tools.release_foundation.trusted_tools import sanitized_release_environment

    if (
        type(timeout_seconds) not in (int, float)
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= MAX_TIMEOUT_SECONDS
        or type(maximum_body_bytes) is not int
        or not 0 < maximum_body_bytes <= MAX_RESPONSE_BODY_BYTES
        or (body is not None and type(body) is not bytes)
        or (body is not None and len(body) > MAX_REQUEST_BODY_BYTES)
    ):
        raise ReleaseValidationError("local HTTP request bounds are invalid")
    try:
        request = _request_envelope(
            method=method,
            url=url,
            body=body,
            headers=headers,
            timeout_seconds=float(timeout_seconds),
            maximum_body_bytes=maximum_body_bytes,
        )
        raw_request = _canonical_json(request)
    except _TransportError as exc:
        raise ReleaseValidationError("local HTTP request is invalid") from exc
    if len(raw_request) > _INPUT_LIMIT:
        raise ReleaseValidationError("local HTTP request exceeded its bound")
    maximum_output = _encoded_response_bound(maximum_body_bytes)
    try:
        raw_response = run_captured_process_bytes(
            (
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).resolve()),
                "--worker",
            ),
            cwd=Path(__file__).resolve().parent,
            environment=sanitized_release_environment(),
            timeout_seconds=float(timeout_seconds),
            label="local HTTP transport",
            maximum_bytes=maximum_output,
            input_bytes=raw_request,
        )
        return _decode_response(raw_response, maximum_body_bytes=maximum_body_bytes)
    except (_TransportError, ReleaseValidationError) as exc:
        raise ReleaseValidationError("local HTTP transport failed") from exc


def _request_envelope(
    *,
    method: object,
    url: object,
    body: object,
    headers: object,
    timeout_seconds: float,
    maximum_body_bytes: int,
) -> dict[str, object]:
    normalized_method = _validate_method(method)
    _parse_url(url)
    normalized_headers = _validate_headers(headers)
    if body is not None and type(body) is not bytes:
        raise _TransportError("HTTP request body is invalid")
    return {
        "schema_id": _SCHEMA_ID,
        "parent_pid": os.getpid(),
        "deadline": time.monotonic() + timeout_seconds,
        "method": normalized_method,
        "url": url,
        "headers": normalized_headers,
        "body_present": body is not None,
        "body_base64": base64.b64encode(body or b"").decode("ascii"),
        "maximum_body_bytes": maximum_body_bytes,
    }


def _worker() -> int:
    raw = sys.stdin.buffer.read(_INPUT_LIMIT + 1)
    if len(raw) > _INPUT_LIMIT:
        raise _TransportError("HTTP request envelope exceeded its bound")
    request = _strict_json(raw)
    if raw != _canonical_json(request):
        raise _TransportError("HTTP request envelope was not canonical")
    if (
        set(request)
        != {
            "schema_id",
            "parent_pid",
            "deadline",
            "method",
            "url",
            "headers",
            "body_present",
            "body_base64",
            "maximum_body_bytes",
        }
        or request.get("schema_id") != _SCHEMA_ID
    ):
        raise _TransportError("HTTP request envelope was invalid")
    parent_pid = request["parent_pid"]
    deadline = request["deadline"]
    maximum = request["maximum_body_bytes"]
    if (
        type(parent_pid) is not int
        or parent_pid <= 1
        or os.getppid() != parent_pid
        or type(deadline) not in (int, float)
        or not math.isfinite(deadline)
        or not time.monotonic() < deadline <= time.monotonic() + MAX_TIMEOUT_SECONDS
        or type(maximum) is not int
        or not 0 < maximum <= MAX_RESPONSE_BODY_BYTES
    ):
        raise _TransportError("HTTP worker authority was invalid")
    method = _validate_method(request["method"])
    host, port, target = _parse_url(request["url"])
    headers = _validate_headers(request["headers"])
    body_present = request["body_present"]
    encoded_body = request["body_base64"]
    if type(body_present) is not bool or type(encoded_body) is not str:
        raise _TransportError("HTTP request body framing was invalid")
    try:
        body = base64.b64decode(encoded_body, validate=True)
    except ValueError as exc:
        raise _TransportError("HTTP request body framing was invalid") from exc
    if len(body) > MAX_REQUEST_BODY_BYTES or (not body_present and body):
        raise _TransportError("HTTP request body framing was invalid")
    stop = threading.Event()
    monitor = threading.Thread(
        target=_monitor_parent,
        args=(parent_pid, stop),
        name="branespace-four-role-http-parent",
        daemon=True,
    )
    monitor.start()
    try:
        status, response_headers, response_body = _raw_request(
            host=host,
            port=port,
            target=target,
            method=method,
            headers=headers,
            body=body if body_present else None,
            deadline=float(deadline),
            maximum_body_bytes=maximum,
        )
        response = {
            "schema_id": _SCHEMA_ID,
            "status": status,
            "headers": response_headers,
            "body_base64": base64.b64encode(response_body).decode("ascii"),
            "body_sha256": f"sha256:{hashlib.sha256(response_body).hexdigest()}",
        }
        sys.stdout.buffer.write(_canonical_json(response))
        sys.stdout.buffer.flush()
        return 0
    finally:
        stop.set()
        monitor.join(timeout=0.2)


def _raw_request(
    *,
    host: str,
    port: int,
    target: str,
    method: str,
    headers: Mapping[str, str],
    body: bytes | None,
    deadline: float,
    maximum_body_bytes: int,
) -> tuple[int, dict[str, str], bytes]:
    request_headers = dict(headers)
    request_headers.setdefault("accept", "application/json")
    lines = [f"{method} {target} HTTP/1.1", f"Host: {host}:{port}"]
    for name in sorted(request_headers):
        rendered = "-".join(part.capitalize() for part in name.split("-"))
        lines.append(f"{rendered}: {request_headers[name]}")
    if body is not None:
        lines.append(f"Content-Length: {len(body)}")
    lines.append("Connection: close")
    request = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + (body or b"")
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        connection.settimeout(_remaining(deadline))
        connection.connect((host, port))
        connection.settimeout(_remaining(deadline))
        connection.sendall(request)
        reader = _SocketReader(connection, deadline=deadline)
        raw_headers = reader.until(b"\r\n\r\n", maximum=MAX_HEADER_BYTES)
        status, response_headers = _parse_response_headers(raw_headers)
        transfer = response_headers.get("transfer-encoding")
        length = response_headers.get("content-length")
        if transfer is not None and length is not None:
            raise _TransportError("HTTP response framing was ambiguous")
        if transfer is not None:
            if transfer.lower() != "chunked":
                raise _TransportError("HTTP transfer encoding was unsupported")
            response_body = _read_chunked(reader, maximum=maximum_body_bytes)
            reader.require_eof()
        elif length is not None:
            if re.fullmatch(r"0|[1-9][0-9]*", length) is None:
                raise _TransportError("HTTP content length was invalid")
            size = int(length)
            if size > maximum_body_bytes:
                raise _TransportError("HTTP body exceeded its bound")
            response_body = reader.exact(size)
            reader.require_eof()
        else:
            response_body = reader.to_eof(maximum=maximum_body_bytes)
        return status, response_headers, response_body
    except (OSError, TimeoutError) as exc:
        raise _TransportError("numeric-loopback HTTP exchange failed") from exc
    finally:
        connection.close()


def _parse_response_headers(raw: bytes) -> tuple[int, dict[str, str]]:
    if not raw.endswith(b"\r\n\r\n"):
        raise _TransportError("HTTP headers were incomplete")
    lines = raw[:-4].split(b"\r\n")
    try:
        status_line = lines[0].decode("ascii")
    except (IndexError, UnicodeError) as exc:
        raise _TransportError("HTTP status line was invalid") from exc
    matched = re.fullmatch(r"HTTP/1\.[01] ([1-5][0-9]{2})(?: [\x20-\x7e]*)?", status_line)
    if matched is None:
        raise _TransportError("HTTP status line was invalid")
    headers: dict[str, str] = {}
    for raw_line in lines[1:]:
        if not raw_line or raw_line[:1] in {b" ", b"\t"}:
            raise _TransportError("HTTP header line was invalid")
        raw_name, separator, raw_value = raw_line.partition(b":")
        try:
            name = raw_name.decode("ascii").lower()
            value = raw_value.decode("ascii").strip(" \t")
        except UnicodeError as exc:
            raise _TransportError("HTTP header was invalid") from exc
        if (
            not separator
            or _HEADER_NAME.fullmatch(name) is None
            or name in headers
            or not _valid_header_value(value)
        ):
            raise _TransportError("HTTP header inventory was invalid")
        headers[name] = value
    return int(matched.group(1)), headers


def _read_chunked(reader: _SocketReader, *, maximum: int) -> bytes:
    result = bytearray()
    while True:
        raw_line = reader.until(b"\r\n", maximum=1024)[:-2]
        raw_size, separator, extension = raw_line.partition(b";")
        if re.fullmatch(rb"[0-9A-Fa-f]+", raw_size) is None or (
            separator and any(byte < 0x20 or byte > 0x7E for byte in extension)
        ):
            raise _TransportError("HTTP chunk size was invalid")
        size = int(raw_size, 16)
        if size == 0:
            _read_trailers(reader)
            return bytes(result)
        if len(result) + size > maximum:
            raise _TransportError("HTTP body exceeded its bound")
        result.extend(reader.exact(size))
        if reader.exact(2) != b"\r\n":
            raise _TransportError("HTTP chunk terminator was invalid")


def _read_trailers(reader: _SocketReader) -> None:
    consumed = 0
    while True:
        line = reader.until(b"\r\n", maximum=MAX_HEADER_BYTES - consumed)
        consumed += len(line)
        if line == b"\r\n":
            return
        raw_name, separator, raw_value = line[:-2].partition(b":")
        if (
            not separator
            or _HEADER_NAME.fullmatch(raw_name.decode("ascii", "ignore")) is None
            or any(byte < 0x20 and byte != 0x09 for byte in raw_value)
            or any(byte > 0x7E for byte in raw_value)
        ):
            raise _TransportError("HTTP trailer was invalid")


def _parse_url(value: object) -> tuple[str, int, str]:
    if type(value) is not str:
        raise _TransportError("HTTP URL was invalid")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise _TransportError("HTTP URL was invalid") from exc
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    expected = f"http://127.0.0.1:{port}{target}"
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 1 <= port <= 65_535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or value != expected
        or not 0 < len(target) <= 8192
        or not target.startswith("/")
        or any(ord(character) < 0x21 or ord(character) > 0x7E for character in target)
    ):
        raise _TransportError("HTTP URL was invalid")
    return "127.0.0.1", port, target


def _validate_method(value: object) -> str:
    if type(value) is not str or value not in {"GET", "POST"}:
        raise _TransportError("HTTP method was invalid")
    return value


def _validate_headers(value: object) -> dict[str, str]:
    if type(value) is not dict and not isinstance(value, Mapping):
        raise _TransportError("HTTP request headers were invalid")
    result: dict[str, str] = {}
    total = 0
    for raw_name, raw_value in value.items():
        if type(raw_name) is not str or type(raw_value) is not str:
            raise _TransportError("HTTP request headers were invalid")
        name = raw_name.lower()
        total += len(name.encode("ascii", "ignore")) + len(raw_value.encode("ascii", "ignore"))
        if (
            _HEADER_NAME.fullmatch(raw_name) is None
            or name in result
            or name in _FORBIDDEN_REQUEST_HEADERS
            or not _valid_header_value(raw_value)
            or total > MAX_HEADER_BYTES
            or len(result) >= 64
        ):
            raise _TransportError("HTTP request headers were invalid")
        result[name] = raw_value
    return result


def _valid_header_value(value: str) -> bool:
    try:
        encoded = value.encode("ascii")
    except UnicodeError:
        return False
    return all(byte == 0x09 or 0x20 <= byte <= 0x7E for byte in encoded)


def _decode_response(raw: bytes, *, maximum_body_bytes: int) -> LocalHttpResponse:
    response = _strict_json(raw)
    if (
        raw != _canonical_json(response)
        or set(response)
        != {
            "schema_id",
            "status",
            "headers",
            "body_base64",
            "body_sha256",
        }
        or response.get("schema_id") != _SCHEMA_ID
    ):
        raise _TransportError("HTTP response envelope was invalid")
    status = response["status"]
    headers = _validate_response_header_mapping(response["headers"])
    encoded_body = response["body_base64"]
    digest = response["body_sha256"]
    if type(status) is not int or not 100 <= status <= 599 or type(encoded_body) is not str:
        raise _TransportError("HTTP response envelope was invalid")
    try:
        body = base64.b64decode(encoded_body, validate=True)
    except ValueError as exc:
        raise _TransportError("HTTP response envelope was invalid") from exc
    expected_digest = f"sha256:{hashlib.sha256(body).hexdigest()}"
    if len(body) > maximum_body_bytes or digest != expected_digest:
        raise _TransportError("HTTP response envelope was invalid")
    return LocalHttpResponse(status=status, body=body, headers=headers)


def _validate_response_header_mapping(value: object) -> dict[str, str]:
    if type(value) is not dict or len(value) > 128:
        raise _TransportError("HTTP response headers were invalid")
    result: dict[str, str] = {}
    total = 0
    for name, item in value.items():
        if type(name) is not str or type(item) is not str:
            raise _TransportError("HTTP response headers were invalid")
        total += len(name) + len(item)
        if (
            name != name.lower()
            or _HEADER_NAME.fullmatch(name) is None
            or not _valid_header_value(item)
            or total > MAX_HEADER_BYTES
        ):
            raise _TransportError("HTTP response headers were invalid")
        result[name] = item
    return result


def _strict_json(raw: bytes) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise _TransportError("HTTP transport JSON was invalid") from exc
    if type(value) is not dict:
        raise _TransportError("HTTP transport JSON was invalid")
    return value


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise _TransportError("HTTP transport JSON was invalid") from exc


def _encoded_response_bound(maximum_body_bytes: int) -> int:
    return 4 * ((maximum_body_bytes + 2) // 3) + 2 * MAX_HEADER_BYTES + 4096


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _TransportError("HTTP absolute deadline expired")
    return remaining


def _monitor_parent(parent_pid: int, stop: threading.Event) -> None:
    while not stop.wait(0.02):
        if os.getppid() != parent_pid:
            os._exit(72)


def _main() -> int:
    if sys.argv != [str(Path(__file__)), "--worker"] and sys.argv[1:] != ["--worker"]:
        return 2
    try:
        return _worker()
    except OSError, ValueError, _TransportError:
        return 2


if __name__ == "__main__":
    raise SystemExit(_main())


__all__ = ("LocalHttpResponse", "request_local_http")
