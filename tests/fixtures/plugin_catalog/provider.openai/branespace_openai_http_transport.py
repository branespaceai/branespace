"""Absolute-deadline HTTP custody for the first-party OpenAI provider."""

from __future__ import annotations

import base64
import json
import math
import os
import queue
import struct
import subprocess
import sys
import threading
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from time import monotonic

HTTP_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_HTTP_RESPONSE_READ_CHUNK_BYTES = 64 * 1024
_HTTP_TRANSPORT_FRAME_HEADER = struct.Struct(">cQ")
_HTTP_TRANSPORT_INPUT_LENGTH = struct.Struct(">Q")
_HTTP_TRANSPORT_MAX_INPUT_BYTES = 32 * 1024 * 1024
_HTTP_TRANSPORT_SUCCESS = b"S"
_HTTP_TRANSPORT_CHUNK = b"C"
_HTTP_TRANSPORT_TIMEOUT = b"T"
_HTTP_TRANSPORT_HTTP_FAILURE = b"H"
_HTTP_TRANSPORT_REQUEST_REJECTED = b"R"
_HTTP_TRANSPORT_AUTHENTICATION_FAILED = b"A"
_HTTP_TRANSPORT_ACCESS_DENIED = b"D"
_HTTP_TRANSPORT_RESOURCE_UNAVAILABLE = b"U"
_HTTP_TRANSPORT_RATE_OR_QUOTA_LIMITED = b"Q"
_HTTP_TRANSPORT_PROVIDER_UNAVAILABLE = b"V"
_HTTP_TRANSPORT_NETWORK_FAILURE = b"N"
_HTTP_TRANSPORT_BODY_INVALID = b"B"
_HTTP_TRANSPORT_BODY_OVERSIZED = b"L"
_ALLOWED_URLS = frozenset(
    (
        "https://api.openai.com/v1/embeddings",
        "https://api.openai.com/v1/models",
        "https://api.openai.com/v1/responses",
    )
)


_TRANSPORT_FAILURE_MESSAGES = {
    "request_rejected": "provider request was rejected",
    "authentication_failed": "provider authentication failed",
    "access_denied": "provider access was denied",
    "resource_unavailable": "provider resource was unavailable",
    "rate_or_quota_limited": "provider rate or quota limit was reached",
    "provider_unavailable": "provider was unavailable",
    "timeout": "provider timeout",
    "transport_failed": "provider network failure",
    "provider_failed": "provider failed",
}
_LEGACY_TRANSPORT_FAILURE_CODES = {
    "provider timeout": "timeout",
    "provider network failure": "transport_failed",
    "provider HTTP failure": "provider_failed",
    "provider response body was invalid": "provider_failed",
    "provider response exceeded size limit": "provider_failed",
}


class OpenAIHttpTransportError(RuntimeError):
    """A fixed, content-safe provider transport failure."""

    __slots__ = ("failure_code",)

    def __init__(self, value: object) -> None:
        if type(value) is str and value in _LEGACY_TRANSPORT_FAILURE_CODES:
            failure_code = _LEGACY_TRANSPORT_FAILURE_CODES[value]
            message = value
        elif type(value) is str and value in _TRANSPORT_FAILURE_MESSAGES:
            failure_code = value
            message = _TRANSPORT_FAILURE_MESSAGES[value]
        else:
            failure_code = "provider_failed"
            message = _TRANSPORT_FAILURE_MESSAGES[failure_code]
        self.failure_code = failure_code
        super().__init__(message)


class _TransportSpawnTimeout(Exception):
    pass


class _TransportSpawnFailure(Exception):
    pass


class _TransportProcessAcquisition:
    """Atomically publish one timely process or reap one abandoned late child."""

    def __init__(self, *, custody_read_fd: int) -> None:
        self._condition = threading.Condition()
        self._custody_read_fd = custody_read_fd
        self._state = "pending"
        self._done = False
        self._process: subprocess.Popen[bytes] | None = None
        self._failure: BaseException | None = None
        self._start_gate = threading.Event()
        self._thread = threading.Thread(
            target=self._spawn,
            name="branespace-openai-http-process-acquisition",
            daemon=True,
        )

    def start(self) -> None:
        try:
            self._thread.start()
        except BaseException:
            self.abandon()
            self._start_gate.set()
            if self._thread.ident is None:
                _close_fd(self._custody_read_fd)
            raise
        self._start_gate.set()

    def acquire_until(self, *, deadline: float) -> subprocess.Popen[bytes]:
        cleanup_process: subprocess.Popen[bytes] | None = None
        timed_out = False
        failure: BaseException | None = None
        try:
            with self._condition:
                while not self._done:
                    remaining = deadline - monotonic()
                    if remaining <= 0.0:
                        cleanup_process = self._abandon_locked()
                        timed_out = True
                        break
                    self._condition.wait(remaining)
                if not timed_out and monotonic() >= deadline:
                    cleanup_process = self._abandon_locked()
                    timed_out = True
                elif not timed_out:
                    self._state = "claimed"
                    failure = self._failure
                    process = self._process
                    self._process = None
        except BaseException:
            cleanup_process = self.abandon()
            if cleanup_process is not None:
                _kill_and_reap(cleanup_process)
            raise

        if cleanup_process is not None:
            _kill_and_reap(cleanup_process)
        if timed_out:
            raise _TransportSpawnTimeout
        if failure is not None:
            raise _TransportSpawnFailure from failure
        if process is None:
            raise _TransportSpawnFailure
        return process

    def abandon(self) -> subprocess.Popen[bytes] | None:
        with self._condition:
            return self._abandon_locked()

    def _abandon_locked(self) -> subprocess.Popen[bytes] | None:
        if self._state != "pending":
            return None
        self._state = "abandoned"
        process = self._process
        self._process = None
        return process

    def _spawn(self) -> None:
        self._start_gate.wait()
        with self._condition:
            if self._state != "pending":
                _close_fd(self._custody_read_fd)
                self._condition.notify_all()
                return
        process: subprocess.Popen[bytes] | None = None
        failure: BaseException | None = None
        try:
            process = _spawn_transport_process(self._custody_read_fd)
        except BaseException as error:
            failure = error
        finally:
            _close_fd(self._custody_read_fd)

        with self._condition:
            abandoned = self._state == "abandoned"
            if not abandoned:
                self._process = process
                self._failure = failure
                self._done = True
                self._condition.notify_all()
        if abandoned and process is not None:
            _kill_and_reap(process)


_TRANSPORT_ERRORS = {
    _HTTP_TRANSPORT_TIMEOUT: "timeout",
    _HTTP_TRANSPORT_HTTP_FAILURE: "provider_failed",
    _HTTP_TRANSPORT_REQUEST_REJECTED: "request_rejected",
    _HTTP_TRANSPORT_AUTHENTICATION_FAILED: "authentication_failed",
    _HTTP_TRANSPORT_ACCESS_DENIED: "access_denied",
    _HTTP_TRANSPORT_RESOURCE_UNAVAILABLE: "resource_unavailable",
    _HTTP_TRANSPORT_RATE_OR_QUOTA_LIMITED: "rate_or_quota_limited",
    _HTTP_TRANSPORT_PROVIDER_UNAVAILABLE: "provider_unavailable",
    _HTTP_TRANSPORT_NETWORK_FAILURE: "transport_failed",
    _HTTP_TRANSPORT_BODY_INVALID: "provider_failed",
    _HTTP_TRANSPORT_BODY_OVERSIZED: "provider_failed",
}


def run_openai_http_transport_process(
    request: urllib.request.Request,
    *,
    timeout: int | float,
    max_response_bytes: int = HTTP_MAX_RESPONSE_BYTES,
    on_chunk: Callable[[bytes], None] | None = None,
) -> bytes:
    """Run one request in an owned process bounded by one absolute deadline."""

    if on_chunk is not None and not callable(on_chunk):
        raise OpenAIHttpTransportError("provider network failure")
    timeout_seconds = _validated_timeout(timeout)
    deadline = monotonic() + timeout_seconds
    input_frame = _input_frame(
        request,
        timeout_seconds=timeout_seconds,
        max_response_bytes=max_response_bytes,
        stream_response=on_chunk is not None,
    )
    try:
        custody_read_fd, custody_write_fd = os.pipe()
    except OSError as exc:
        raise OpenAIHttpTransportError("provider network failure") from exc
    acquisition = _TransportProcessAcquisition(custody_read_fd=custody_read_fd)
    try:
        try:
            acquisition.start()
            process = acquisition.acquire_until(deadline=deadline)
        except _TransportSpawnTimeout as exc:
            raise OpenAIHttpTransportError("provider timeout") from exc
        except (OSError, _TransportSpawnFailure, RuntimeError) as exc:
            raise OpenAIHttpTransportError("provider network failure") from exc
        except BaseException:
            cleanup_process = acquisition.abandon()
            if cleanup_process is not None:
                _kill_and_reap(cleanup_process)
            raise

        if on_chunk is None:
            try:
                remaining = deadline - monotonic()
                if remaining <= 0.0:
                    raise subprocess.TimeoutExpired(process.args, timeout_seconds)
                output, _ = process.communicate(input=input_frame, timeout=remaining)
                if monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(process.args, timeout_seconds)
            except subprocess.TimeoutExpired as exc:
                _kill_and_reap(process)
                raise OpenAIHttpTransportError("provider timeout") from exc
            except BaseException:
                _kill_and_reap(process)
                raise

            if process.returncode != 0:
                raise OpenAIHttpTransportError("provider network failure")
            return _parse_output(output)

        return _read_streaming_output(
            process,
            input_frame=input_frame,
            deadline=deadline,
            timeout_seconds=timeout_seconds,
            max_response_bytes=max_response_bytes,
            on_chunk=on_chunk,
        )
    finally:
        _close_fd(custody_write_fd)


def _spawn_transport_process(custody_read_fd: int) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        (
            sys.executable,
            "-I",
            "-B",
            "-c",
            _HTTP_TRANSPORT_CHILD_PROGRAM,
            str(custody_read_fd),
        ),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        shell=False,
        close_fds=True,
        pass_fds=(custody_read_fd,),
    )


def _validated_timeout(value: object) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise OpenAIHttpTransportError("provider timeout")
    return float(value)


def _input_frame(
    request: urllib.request.Request,
    *,
    timeout_seconds: float,
    max_response_bytes: int,
    stream_response: bool,
) -> bytes:
    _require_openai_url(request.full_url)
    body = request.data
    method = request.get_method()
    if method == "POST":
        if type(body) is not bytes:
            raise OpenAIHttpTransportError("provider network failure")
    elif method == "GET":
        if body is not None:
            raise OpenAIHttpTransportError("provider network failure")
    else:
        raise OpenAIHttpTransportError("provider network failure")
    if (
        type(max_response_bytes) is not int
        or not 1 <= max_response_bytes <= HTTP_MAX_RESPONSE_BYTES
    ):
        raise OpenAIHttpTransportError("provider network failure")
    headers = dict(request.header_items())
    if any(type(name) is not str or type(value) is not str for name, value in headers.items()):
        raise OpenAIHttpTransportError("provider network failure")
    payload = json.dumps(
        {
            "schema_version": 1,
            "method": method,
            "url": request.full_url,
            "headers": headers,
            "body_present": body is not None,
            "body_base64": base64.b64encode(body or b"").decode("ascii"),
            "timeout_seconds": timeout_seconds,
            "max_response_bytes": max_response_bytes,
            "stream_response": stream_response,
        },
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    if len(payload) > _HTTP_TRANSPORT_MAX_INPUT_BYTES:
        raise OpenAIHttpTransportError("provider network failure")
    return _HTTP_TRANSPORT_INPUT_LENGTH.pack(len(payload)) + payload


def _read_streaming_output(
    process: subprocess.Popen[bytes],
    *,
    input_frame: bytes,
    deadline: float,
    timeout_seconds: float,
    max_response_bytes: int,
    on_chunk: Callable[[bytes], None],
) -> bytes:
    """Relay framed response chunks on the invoking thread under one deadline."""

    if process.stdin is None or process.stdout is None:
        _kill_and_reap(process)
        raise OpenAIHttpTransportError("provider network failure")
    frames: queue.Queue[tuple[bytes, bytes] | BaseException] = queue.Queue()

    def read_frames() -> None:
        try:
            while True:
                raw_header = _read_exact(process.stdout, _HTTP_TRANSPORT_FRAME_HEADER.size)
                status, body_length = _HTTP_TRANSPORT_FRAME_HEADER.unpack(raw_header)
                if body_length > max_response_bytes:
                    raise OpenAIHttpTransportError("provider_failed")
                body = _read_exact(process.stdout, body_length)
                frames.put((status, body))
                if status != _HTTP_TRANSPORT_CHUNK:
                    return
        except BaseException as exc:
            frames.put(exc)

    reader = threading.Thread(
        target=read_frames,
        name="branespace-openai-http-stream-reader",
        daemon=True,
    )
    try:
        written = process.stdin.write(input_frame)
        if written != len(input_frame):
            raise OpenAIHttpTransportError("provider network failure")
        process.stdin.close()
        reader.start()
        collected: list[bytes] = []
        total_bytes = 0
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0.0:
                raise subprocess.TimeoutExpired(process.args, timeout_seconds)
            try:
                frame = frames.get(timeout=remaining)
            except queue.Empty as exc:
                raise subprocess.TimeoutExpired(process.args, timeout_seconds) from exc
            if isinstance(frame, BaseException):
                raise frame
            status, body = frame
            if status == _HTTP_TRANSPORT_CHUNK:
                if not body:
                    raise OpenAIHttpTransportError("provider_failed")
                total_bytes += len(body)
                if total_bytes > max_response_bytes:
                    raise OpenAIHttpTransportError("provider response exceeded size limit")
                collected.append(body)
                try:
                    on_chunk(body)
                except Exception as exc:
                    raise OpenAIHttpTransportError("provider_failed") from exc
                continue
            if body:
                raise OpenAIHttpTransportError("provider_failed")
            if status != _HTTP_TRANSPORT_SUCCESS:
                try:
                    failure_code = _TRANSPORT_ERRORS[status]
                except KeyError:
                    failure_code = "provider_failed"
                raise OpenAIHttpTransportError(failure_code)
            break

        remaining = deadline - monotonic()
        if remaining <= 0.0:
            raise subprocess.TimeoutExpired(process.args, timeout_seconds)
        process.wait(timeout=remaining)
        if monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout_seconds)
        if process.returncode != 0:
            raise OpenAIHttpTransportError("provider network failure")
        reader.join(timeout=0)
        return b"".join(collected)
    except subprocess.TimeoutExpired as exc:
        _kill_and_reap(process)
        raise OpenAIHttpTransportError("provider timeout") from exc
    except BaseException:
        _kill_and_reap(process)
        raise


def _read_exact(stream: object, amount: int) -> bytes:
    read = getattr(stream, "read", None)
    if not callable(read):
        raise OpenAIHttpTransportError("provider_failed")
    chunks: list[bytes] = []
    remaining = amount
    while remaining:
        chunk = read(remaining)
        if type(chunk) is not bytes or not chunk:
            raise OpenAIHttpTransportError("provider_failed")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _require_openai_url(value: object) -> None:
    if type(value) is not str or value not in _ALLOWED_URLS:
        raise OpenAIHttpTransportError("provider network failure")


def _parse_output(output: object) -> bytes:
    if type(output) is not bytes or len(output) < _HTTP_TRANSPORT_FRAME_HEADER.size:
        raise OpenAIHttpTransportError("provider_failed")
    status, body_length = _HTTP_TRANSPORT_FRAME_HEADER.unpack_from(output)
    body = output[_HTTP_TRANSPORT_FRAME_HEADER.size :]
    if body_length != len(body) or body_length > HTTP_MAX_RESPONSE_BYTES:
        raise OpenAIHttpTransportError("provider_failed")
    if status == _HTTP_TRANSPORT_SUCCESS:
        return body
    if body:
        raise OpenAIHttpTransportError("provider_failed")
    try:
        failure_code = _TRANSPORT_ERRORS[status]
    except KeyError:
        raise OpenAIHttpTransportError("provider_failed") from None
    raise OpenAIHttpTransportError(failure_code)


def _kill_and_reap(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        with suppress(ProcessLookupError):
            process.kill()
    with suppress(OSError, ValueError):
        process.communicate()
    if process.poll() is None:
        with suppress(OSError):
            process.wait()


def _close_fd(file_descriptor: int) -> None:
    with suppress(OSError):
        os.close(file_descriptor)


# The child executes only this already-loaded, verified source constant. Request
# data and credentials travel exclusively through the framed stdin pipe.
_HTTP_TRANSPORT_CHILD_PROGRAM = r"""
import base64
import http.client
import json
import math
import os
import struct
import sys
import threading
import urllib.error
import urllib.request

FRAME_HEADER = struct.Struct(">cQ")
INPUT_LENGTH = struct.Struct(">Q")
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
SUCCESS = b"S"
CHUNK = b"C"
TIMEOUT = b"T"
HTTP_FAILURE = b"H"
REQUEST_REJECTED = b"R"
AUTHENTICATION_FAILED = b"A"
ACCESS_DENIED = b"D"
RESOURCE_UNAVAILABLE = b"U"
RATE_OR_QUOTA_LIMITED = b"Q"
PROVIDER_UNAVAILABLE = b"V"
NETWORK_FAILURE = b"N"
BODY_INVALID = b"B"
BODY_OVERSIZED = b"L"
ALLOWED_URLS = frozenset((
    "https://api.openai.com/v1/embeddings",
    "https://api.openai.com/v1/models",
    "https://api.openai.com/v1/responses",
))

class RedirectRejected(Exception):
    pass

class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        file_pointer.close()
        raise RedirectRejected

class BodyInvalid(Exception):
    pass

class BodyOversized(Exception):
    pass

def require_url(value):
    if type(value) is not str or value not in ALLOWED_URLS:
        raise ValueError

def http_failure_status(value):
    if type(value) is not int:
        return HTTP_FAILURE
    if value in (400, 409, 422):
        return REQUEST_REJECTED
    if value == 401:
        return AUTHENTICATION_FAILED
    if value == 403:
        return ACCESS_DENIED
    if value == 404:
        return RESOURCE_UNAVAILABLE
    if value == 429:
        return RATE_OR_QUOTA_LIMITED
    if 500 <= value <= 599:
        return PROVIDER_UNAVAILABLE
    return HTTP_FAILURE

def read_input():
    raw_length = sys.stdin.buffer.read(INPUT_LENGTH.size)
    if len(raw_length) != INPUT_LENGTH.size:
        raise ValueError
    (payload_length,) = INPUT_LENGTH.unpack(raw_length)
    if payload_length > MAX_INPUT_BYTES:
        raise ValueError
    raw_payload = sys.stdin.buffer.read(payload_length)
    if len(raw_payload) != payload_length or sys.stdin.buffer.read(1):
        raise ValueError
    payload = json.loads(raw_payload.decode("ascii"))
    fields = {
        "schema_version", "method", "url", "headers", "body_present",
        "body_base64", "timeout_seconds", "max_response_bytes", "stream_response",
    }
    if type(payload) is not dict or set(payload) != fields or payload["schema_version"] != 1:
        raise ValueError
    if payload["method"] not in ("GET", "POST"):
        raise ValueError
    require_url(payload["url"])
    if type(payload["headers"]) is not dict or any(
        type(name) is not str or type(value) is not str
        for name, value in payload["headers"].items()
    ):
        raise ValueError
    if type(payload["body_present"]) is not bool or type(payload["body_base64"]) is not str:
        raise ValueError
    if payload["body_present"] != (payload["method"] == "POST"):
        raise ValueError
    timeout = payload["timeout_seconds"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError
    if (
        type(payload["max_response_bytes"]) is not int
        or not 1 <= payload["max_response_bytes"] <= MAX_RESPONSE_BYTES
    ):
        raise ValueError
    if type(payload["stream_response"]) is not bool:
        raise ValueError
    return payload

def custody_monitor(file_descriptor):
    try:
        while os.read(file_descriptor, 1):
            pass
    except OSError:
        pass
    finally:
        try:
            os.close(file_descriptor)
        except OSError:
            pass
    os._exit(70)

def write_frame(status, body):
    sys.stdout.buffer.write(FRAME_HEADER.pack(status, len(body)) + body)
    sys.stdout.buffer.flush()

def read_body(response, max_response_bytes, stream_response):
    read1 = getattr(response, "read1", None)
    if not callable(read1):
        raise BodyInvalid
    chunks = []
    total_bytes = 0
    while True:
        remaining = max_response_bytes + 1 - total_bytes
        chunk = read1(min(READ_CHUNK_BYTES, remaining))
        if type(chunk) is not bytes:
            raise BodyInvalid
        if not chunk:
            return b"".join(chunks)
        total_bytes += len(chunk)
        if total_bytes > max_response_bytes:
            raise BodyOversized
        if stream_response:
            write_frame(CHUNK, chunk)
        else:
            chunks.append(chunk)

def perform(payload):
    try:
        body = base64.b64decode(payload["body_base64"], validate=True)
        if not payload["body_present"] and body:
            raise ValueError
        request = urllib.request.Request(
            payload["url"],
            data=body if payload["body_present"] else None,
            headers=payload["headers"],
            method=payload["method"],
        )
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            RejectRedirects(),
        )
        with opener.open(request, timeout=payload["timeout_seconds"]) as response:
            return SUCCESS, read_body(
                response,
                payload["max_response_bytes"],
                payload["stream_response"],
            )
    except TimeoutError:
        return TIMEOUT, b""
    except urllib.error.HTTPError as error:
        status = http_failure_status(error.code)
        error.close()
        return status, b""
    except urllib.error.URLError as error:
        return (TIMEOUT if isinstance(error.reason, TimeoutError) else NETWORK_FAILURE), b""
    except RedirectRejected:
        return NETWORK_FAILURE, b""
    except BodyInvalid:
        return BODY_INVALID, b""
    except BodyOversized:
        return BODY_OVERSIZED, b""
    except (http.client.HTTPException, OSError, ValueError):
        return NETWORK_FAILURE, b""

def main():
    if len(sys.argv) != 2:
        return 2
    try:
        custody_fd = int(sys.argv[1])
        if custody_fd < 3:
            raise ValueError
        threading.Thread(target=custody_monitor, args=(custody_fd,), daemon=True).start()
        status, body = perform(read_input())
    except BaseException:
        status, body = NETWORK_FAILURE, b""
    try:
        write_frame(status, body)
    except BaseException:
        return 1
    return 0

raise SystemExit(main())
"""


__all__ = (
    "HTTP_MAX_RESPONSE_BYTES",
    "OpenAIHttpTransportError",
    "run_openai_http_transport_process",
)
