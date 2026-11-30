"""Absolute-deadline HTTP custody for the first-party Ollama provider."""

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
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from time import monotonic

HTTP_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_HTTP_RESPONSE_READ_CHUNK_BYTES = 64 * 1024
_HTTP_TRANSPORT_FRAME_HEADER = struct.Struct(">cQ")
_HTTP_TRANSPORT_INPUT_LENGTH = struct.Struct(">Q")
_HTTP_TRANSPORT_MAX_INPUT_BYTES = 32 * 1024 * 1024
# Retain 32 MiB for the contextual base; add base64(3 * (16 MiB exchange
# + 1 MiB catalogue) + 1024 * 256 + 37 * 128 bytes of native framing).
# This is below 101 MiB; 104 MiB is the finite v4-only parent allowance.
HTTP_UNIFIED_MAX_INPUT_BYTES = 104 * 1024 * 1024
_HTTP_TRANSPORT_SUCCESS = b"S"
_HTTP_TRANSPORT_CHUNK = b"C"
_HTTP_TRANSPORT_TIMEOUT = b"T"
_HTTP_TRANSPORT_HTTP_FAILURE = b"H"
_HTTP_TRANSPORT_ERROR_RESPONSE = b"E"
_HTTP_TRANSPORT_NETWORK_FAILURE = b"N"
_HTTP_TRANSPORT_BODY_INVALID = b"B"
_HTTP_TRANSPORT_BODY_OVERSIZED = b"L"
_LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))
_ALLOWED_PATHS = frozenset(
    ("/api/tags", "/api/show", "/api/ps", "/api/generate", "/api/embed", "/api/chat")
)


class OllamaHttpTransportError(RuntimeError):
    """A fixed, content-safe provider transport failure."""


class OllamaHttpErrorResponse(OllamaHttpTransportError):
    """The selected endpoint returned an HTTP error before any response data."""


class OllamaImageInputUnsupported(OllamaHttpTransportError):
    """The endpoint explicitly refused image input before generation."""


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
            name="branespace-ollama-http-process-acquisition",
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
    _HTTP_TRANSPORT_TIMEOUT: "provider timeout",
    _HTTP_TRANSPORT_HTTP_FAILURE: "provider HTTP failure",
    _HTTP_TRANSPORT_NETWORK_FAILURE: "provider network failure",
    _HTTP_TRANSPORT_BODY_INVALID: "provider response body was invalid",
    _HTTP_TRANSPORT_BODY_OVERSIZED: "provider response exceeded size limit",
}


def run_ollama_http_transport_process(
    request: urllib.request.Request,
    *,
    timeout: int | float,
    on_chunk: Callable[[bytes], None] | None = None,
    max_input_bytes: int = _HTTP_TRANSPORT_MAX_INPUT_BYTES,
) -> bytes:
    """Run one request in an owned process bounded by one absolute deadline."""

    if on_chunk is not None and not callable(on_chunk):
        raise OllamaHttpTransportError("provider network failure")
    timeout_seconds = _validated_timeout(timeout)
    deadline = monotonic() + timeout_seconds
    input_frame = _input_frame(
        request,
        timeout_seconds=timeout_seconds,
        stream_response=on_chunk is not None,
        max_input_bytes=max_input_bytes,
    )
    try:
        custody_read_fd, custody_write_fd = os.pipe()
    except OSError as exc:
        raise OllamaHttpTransportError("provider network failure") from exc
    acquisition = _TransportProcessAcquisition(custody_read_fd=custody_read_fd)
    try:
        try:
            acquisition.start()
            process = acquisition.acquire_until(deadline=deadline)
        except _TransportSpawnTimeout as exc:
            raise OllamaHttpTransportError("provider timeout") from exc
        except (OSError, _TransportSpawnFailure, RuntimeError) as exc:
            raise OllamaHttpTransportError("provider network failure") from exc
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
                raise OllamaHttpTransportError("provider timeout") from exc
            except BaseException:
                _kill_and_reap(process)
                raise

            if process.returncode != 0:
                raise OllamaHttpTransportError("provider network failure")
            return _parse_output(output)

        return _read_streaming_output(
            process,
            input_frame=input_frame,
            deadline=deadline,
            timeout_seconds=timeout_seconds,
            on_chunk=on_chunk,
        )
    finally:
        _close_fd(custody_write_fd)


def _spawn_transport_process(custody_read_fd: int) -> subprocess.Popen[bytes]:
    command = (sys.executable, "-I", "-B", "-c", _HTTP_TRANSPORT_CHILD_PROGRAM)
    options = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "shell": False,
        "close_fds": True,
    }
    if os.name != "nt":
        return subprocess.Popen(
            (*command, str(custody_read_fd)), pass_fds=(custody_read_fd,), **options
        )

    import msvcrt

    # CRT descriptors are process-local on Windows. Inherit only the native
    # read handle; the noninheritable writer remains exclusively with the parent.
    custody_handle = msvcrt.get_osfhandle(custody_read_fd)
    startup = subprocess.STARTUPINFO()
    startup.lpAttributeList = {"handle_list": [custody_handle]}
    process = None
    try:
        os.set_handle_inheritable(custody_handle, True)
        process = subprocess.Popen((*command, str(custody_handle)), startupinfo=startup, **options)
    finally:
        try:
            os.set_handle_inheritable(custody_handle, False)
        except BaseException:
            # A cleanup failure must not lose an already-created child's owner.
            if process is not None:
                _kill_and_reap(process)
            raise
    return process


def _validated_timeout(value: object) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise OllamaHttpTransportError("provider timeout")
    return float(value)


def _input_frame(
    request: urllib.request.Request,
    *,
    timeout_seconds: float,
    stream_response: bool,
    max_input_bytes: int = _HTTP_TRANSPORT_MAX_INPUT_BYTES,
) -> bytes:
    _require_ollama_url(request.full_url)
    body = request.data
    if body is not None and type(body) is not bytes:
        raise OllamaHttpTransportError("provider network failure")
    method = request.get_method()
    if method not in ("GET", "POST"):
        raise OllamaHttpTransportError("provider network failure")
    headers = dict(request.header_items())
    if any(type(name) is not str or type(value) is not str for name, value in headers.items()):
        raise OllamaHttpTransportError("provider network failure")
    payload = json.dumps(
        {
            "schema_version": 1,
            "method": method,
            "url": request.full_url,
            "headers": headers,
            "body_present": body is not None,
            "body_base64": base64.b64encode(body or b"").decode("ascii"),
            "timeout_seconds": timeout_seconds,
            "max_response_bytes": HTTP_MAX_RESPONSE_BYTES,
            "stream_response": stream_response,
        },
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    if (
        type(max_input_bytes) is not int
        or max_input_bytes not in (_HTTP_TRANSPORT_MAX_INPUT_BYTES, HTTP_UNIFIED_MAX_INPUT_BYTES)
        or len(payload) > max_input_bytes
    ):
        raise OllamaHttpTransportError("provider network failure")
    return _HTTP_TRANSPORT_INPUT_LENGTH.pack(len(payload)) + payload


def _read_streaming_output(
    process: subprocess.Popen[bytes],
    *,
    input_frame: bytes,
    deadline: float,
    timeout_seconds: float,
    on_chunk: Callable[[bytes], None],
) -> bytes:
    """Relay framed response chunks on the invoking thread under one deadline."""

    if process.stdin is None or process.stdout is None:
        _kill_and_reap(process)
        raise OllamaHttpTransportError("provider network failure")
    frames: queue.Queue[tuple[bytes, bytes] | BaseException] = queue.Queue()

    def read_frames() -> None:
        try:
            while True:
                raw_header = _read_exact(process.stdout, _HTTP_TRANSPORT_FRAME_HEADER.size)
                status, body_length = _HTTP_TRANSPORT_FRAME_HEADER.unpack(raw_header)
                if body_length > HTTP_MAX_RESPONSE_BYTES:
                    raise OllamaHttpTransportError("provider network failure")
                body = _read_exact(process.stdout, body_length)
                frames.put((status, body))
                if status != _HTTP_TRANSPORT_CHUNK:
                    return
        except BaseException as exc:
            frames.put(exc)

    reader = threading.Thread(
        target=read_frames,
        name="branespace-ollama-http-stream-reader",
        daemon=True,
    )
    try:
        written = process.stdin.write(input_frame)
        if written != len(input_frame):
            raise OllamaHttpTransportError("provider network failure")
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
                    raise OllamaHttpTransportError("provider network failure")
                total_bytes += len(body)
                if total_bytes > HTTP_MAX_RESPONSE_BYTES:
                    raise OllamaHttpTransportError("provider response exceeded size limit")
                collected.append(body)
                on_chunk(body)
                continue
            if body:
                raise OllamaHttpTransportError("provider network failure")
            if status != _HTTP_TRANSPORT_SUCCESS:
                if status == b"I" and not collected:
                    raise OllamaImageInputUnsupported("provider model does not support image input")
                if status == _HTTP_TRANSPORT_ERROR_RESPONSE and not collected:
                    raise OllamaHttpErrorResponse("provider HTTP failure")
                try:
                    message = _TRANSPORT_ERRORS[status]
                except KeyError:
                    message = "provider network failure"
                raise OllamaHttpTransportError(message)
            break

        remaining = deadline - monotonic()
        if remaining <= 0.0:
            raise subprocess.TimeoutExpired(process.args, timeout_seconds)
        process.wait(timeout=remaining)
        if monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout_seconds)
        if process.returncode != 0:
            raise OllamaHttpTransportError("provider network failure")
        reader.join(timeout=max(0.0, deadline - monotonic()))
        if reader.is_alive() or monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout_seconds)
        process.stdout.close()
        return b"".join(collected)
    except subprocess.TimeoutExpired as exc:
        _kill_and_reap(process)
        raise OllamaHttpTransportError("provider timeout") from exc
    except BaseException:
        _kill_and_reap(process)
        raise


def _read_exact(stream: object, amount: int) -> bytes:
    read = getattr(stream, "read", None)
    if not callable(read):
        raise OllamaHttpTransportError("provider network failure")
    chunks: list[bytes] = []
    remaining = amount
    while remaining:
        chunk = read(remaining)
        if type(chunk) is not bytes or not chunk:
            raise OllamaHttpTransportError("provider network failure")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _require_ollama_url(value: object) -> None:
    if type(value) is not str:
        raise OllamaHttpTransportError("provider network failure")
    parsed = urllib.parse.urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise OllamaHttpTransportError("provider network failure") from None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in _LOOPBACK_HOSTS
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in _ALLOWED_PATHS
    ):
        raise OllamaHttpTransportError("provider network failure")


def _parse_output(output: object) -> bytes:
    if type(output) is not bytes or len(output) < _HTTP_TRANSPORT_FRAME_HEADER.size:
        raise OllamaHttpTransportError("provider network failure")
    status, body_length = _HTTP_TRANSPORT_FRAME_HEADER.unpack_from(output)
    body = output[_HTTP_TRANSPORT_FRAME_HEADER.size :]
    if body_length != len(body) or body_length > HTTP_MAX_RESPONSE_BYTES:
        raise OllamaHttpTransportError("provider network failure")
    if status == _HTTP_TRANSPORT_SUCCESS:
        return body
    if body:
        raise OllamaHttpTransportError("provider network failure")
    if status == b"I":
        raise OllamaImageInputUnsupported("provider model does not support image input")
    if status == _HTTP_TRANSPORT_ERROR_RESPONSE:
        raise OllamaHttpErrorResponse("provider HTTP failure")
    try:
        message = _TRANSPORT_ERRORS[status]
    except KeyError:
        raise OllamaHttpTransportError("provider network failure") from None
    raise OllamaHttpTransportError(message)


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
import urllib.parse
import urllib.request

FRAME_HEADER = struct.Struct(">cQ")
INPUT_LENGTH = struct.Struct(">Q")
# Parent enforces 32 MiB by default; only validated v4 opts into 104 MiB.
# This absolute read ceiling precedes parsing and trusts the owned parent pipe.
MAX_INPUT_BYTES = 104 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
SUCCESS = b"S"
CHUNK = b"C"
TIMEOUT = b"T"
HTTP_FAILURE = b"H"
ERROR_RESPONSE = b"E"
NETWORK_FAILURE = b"N"
BODY_INVALID = b"B"
BODY_OVERSIZED = b"L"
LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))
ALLOWED_PATHS = frozenset(("/api/tags", "/api/show", "/api/ps", "/api/generate", "/api/embed", "/api/chat"))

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
    if type(value) is not str:
        raise ValueError
    parsed = urllib.parse.urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError from None
    if (
        parsed.scheme != "http"
        or parsed.hostname not in LOOPBACK_HOSTS
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ALLOWED_PATHS
    ):
        raise ValueError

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
    timeout = payload["timeout_seconds"]
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError
    if payload["max_response_bytes"] != MAX_RESPONSE_BYTES:
        raise ValueError
    if type(payload["stream_response"]) is not bool:
        raise ValueError
    return payload

def custody_descriptor(value):
    descriptor = int(value)
    if descriptor <= 0:
        raise ValueError
    if os.name == "nt":
        import msvcrt
        descriptor = msvcrt.open_osfhandle(
            descriptor, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT
        )
    if descriptor < 3:
        raise ValueError
    return descriptor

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

def read_body(response, stream_response):
    read1 = getattr(response, "read1", None)
    if not callable(read1):
        raise BodyInvalid
    chunks = []
    total_bytes = 0
    while True:
        remaining = MAX_RESPONSE_BYTES + 1 - total_bytes
        chunk = read1(min(READ_CHUNK_BYTES, remaining))
        if type(chunk) is not bytes:
            raise BodyInvalid
        if not chunk:
            return b"".join(chunks)
        total_bytes += len(chunk)
        if total_bytes > MAX_RESPONSE_BYTES:
            raise BodyOversized
        if stream_response:
            write_frame(CHUNK, chunk)
        else:
            chunks.append(chunk)

def rejects_model_image_input(error, request, body):
    if error.code not in (400, 422) or request.get_method() != "POST":
        return False
    if not request.full_url.endswith(("/api/chat", "/api/generate")):
        return False
    try:
        native = json.loads(body)
        model = native["model"]
        if not native.get("images") and not any(
            isinstance(item, dict) and item.get("role") == "user" and item.get("images")
            for item in native.get("messages", ())
        ):
            return False
        raw = error.read(4097)
        if len(raw) > 4096:
            return False
        detail = json.loads(raw)
        return detail.get("error") in (
            "this model does not support images", "model does not support images",
            "this model does not support vision", "model does not support vision",
            f'{model} does not support images', f'{model} does not support vision',
            f'"{model}" does not support images', f'"{model}" does not support vision',
        )
    except (http.client.HTTPException, AttributeError, KeyError, OSError, ValueError, TypeError, RecursionError):
        return False

def perform(payload):
    try:
        body = base64.b64decode(payload["body_base64"], validate=True)
        request = urllib.request.Request(
            payload["url"],
            data=body if payload["body_present"] else None,
            headers=payload["headers"],
            method=payload["method"],
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), RejectRedirects())
        with opener.open(request, timeout=payload["timeout_seconds"]) as response:
            return SUCCESS, read_body(response, payload["stream_response"])
    except TimeoutError:
        return TIMEOUT, b""
    except urllib.error.HTTPError as error:
        try:
            if rejects_model_image_input(error, request, body):
                return b"I", b""
            if 400 <= error.code < 600:
                return ERROR_RESPONSE, b""
            return HTTP_FAILURE, b""
        finally:
            error.close()
    except urllib.error.URLError as error:
        return (TIMEOUT if isinstance(error.reason, TimeoutError) else NETWORK_FAILURE), b""
    except RedirectRejected:
        return HTTP_FAILURE, b""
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
        custody_fd = custody_descriptor(sys.argv[1])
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
    "HTTP_UNIFIED_MAX_INPUT_BYTES",
    "HTTP_MAX_RESPONSE_BYTES",
    "OllamaHttpTransportError",
    "run_ollama_http_transport_process",
)
