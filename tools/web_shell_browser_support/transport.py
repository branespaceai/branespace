"""Bounded, parent-monitored numeric-loopback WebDriver transport."""

from __future__ import annotations

import base64
import json
import math
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tools.web_shell_browser_support.runtime import (
    MAX_COMMAND_TIMEOUT_SECONDS,
    WebShellBrowserError,
    closed_environment,
    create_private_workspace,
    remove_private_workspace,
    validated_port,
)

MAX_RESPONSE_BYTES: Final = 1024 * 1024
MAX_REQUEST_BYTES: Final = 1024 * 1024
HTTP_PROCESS_ACQUISITION_UNKNOWN: Final = (
    "WebDriver HTTP command process acquisition outcome is unknown"
)
_MAX_WORKER_INPUT_BYTES: Final = 2 * 1024 * 1024
_MAX_WORKER_OUTPUT_BYTES: Final = 2 * 1024 * 1024
_MAX_HEADER_BYTES: Final = 64 * 1024
_MAX_HEADER_COUNT: Final = 128
_MAX_IDENTIFIER_BYTES: Final = 256
_PARENT_POLL_SECONDS: Final = 0.05


class _WorkerError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _HttpExchange:
    status: int
    content_type: str
    body: bytes


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: Mapping[str, str],
        newurl: str,
    ) -> None:
        del req, fp, code, msg, headers, newurl
        return None


def run_http_worker(
    parent_pid_text: str,
    port_text: str,
    deadline_text: str,
    maximum_bytes_text: str,
) -> int:
    """Execute one urllib exchange in a parent-monitored, isolated process."""

    try:
        parent_pid = int(parent_pid_text)
        port = validated_port(int(port_text))
        deadline = float(deadline_text)
        maximum_bytes = int(maximum_bytes_text)
    except ValueError, WebShellBrowserError:
        return 2
    now = time.monotonic()
    if (
        parent_pid <= 1
        or os.getppid() != parent_pid
        or os.getpgrp() != os.getpid()
        or not now < deadline <= now + MAX_COMMAND_TIMEOUT_SECONDS
        or not 0 < maximum_bytes <= MAX_RESPONSE_BYTES
    ):
        return 2
    stop = threading.Event()
    monitor = threading.Thread(
        target=_monitor_parent,
        args=(parent_pid, stop),
        name="branespace-webdriver-parent",
        daemon=True,
    )
    monitor.start()
    return_code = 2
    try:
        raw_request = sys.stdin.buffer.read(_MAX_WORKER_INPUT_BYTES + 1)
        if len(raw_request) > _MAX_WORKER_INPUT_BYTES:
            raise _WorkerError("request exceeds bound")
        request = _strict_json(raw_request)
        method, path, body = _decode_worker_request(request)
        exchange = _urllib_exchange(
            port=port,
            method=method,
            path=path,
            body=body,
            deadline=deadline,
            maximum_response_bytes=maximum_bytes,
        )
        output = _canonical_json(
            {
                "body_base64": base64.b64encode(exchange.body).decode("ascii"),
                "content_type": exchange.content_type,
                "status": exchange.status,
            }
        )
        if len(output) > _MAX_WORKER_OUTPUT_BYTES:
            raise _WorkerError("response exceeds worker bound")
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        return_code = 0
    except OSError, _WorkerError, urllib.error.URLError:
        return_code = 2
    finally:
        stop.set()
        monitor.join(timeout=_PARENT_POLL_SECONDS * 2)
    if monitor.is_alive():
        return 2
    return return_code


def _run_http_exchange(
    *,
    port: int,
    method: str,
    path: str,
    body: bytes | None,
    timeout_seconds: float,
    maximum_response_bytes: int,
) -> _HttpExchange:
    from tools.release_foundation.errors import ReleaseValidationError
    from tools.release_foundation.process import run_captured_process_bytes

    workspace = create_private_workspace("branespace-webdriver-http-")
    deadline = time.monotonic() + timeout_seconds
    request_bytes = _canonical_json(
        {
            "body_base64": None if body is None else base64.b64encode(body).decode("ascii"),
            "method": method,
            "path": path,
        }
    )
    try:
        try:
            raw = run_captured_process_bytes(
                (
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(Path(__file__).resolve().parent / "web_shell_browser.py"),
                    "--http-worker",
                    str(os.getpid()),
                    str(port),
                    repr(deadline),
                    str(maximum_response_bytes),
                ),
                cwd=workspace,
                environment=closed_environment(workspace),
                timeout_seconds=timeout_seconds,
                label="WebDriver HTTP command",
                maximum_bytes=_MAX_WORKER_OUTPUT_BYTES,
                input_bytes=request_bytes,
                child_umask=0o077,
            )
        except ReleaseValidationError as exc:
            if str(exc) == HTTP_PROCESS_ACQUISITION_UNKNOWN:
                raise WebShellBrowserError(HTTP_PROCESS_ACQUISITION_UNKNOWN) from None
            raise WebShellBrowserError("WebDriver HTTP command failed") from None
    except BaseException:
        with suppress(BaseException):
            remove_private_workspace(workspace)
        raise
    remove_private_workspace(workspace)
    try:
        value = _strict_json(raw)
        if not isinstance(value, dict) or set(value) != {
            "body_base64",
            "content_type",
            "status",
        }:
            raise _WorkerError("response envelope is invalid")
        status = value["status"]
        content_type = value["content_type"]
        encoded_body = value["body_base64"]
        if (
            type(status) is not int
            or not 100 <= status <= 599
            or not isinstance(content_type, str)
            or not isinstance(encoded_body, str)
        ):
            raise _WorkerError("response envelope is invalid")
        response_body = base64.b64decode(encoded_body, validate=True)
        if len(response_body) > maximum_response_bytes:
            raise _WorkerError("response body exceeds bound")
    except ValueError, _WorkerError:
        raise WebShellBrowserError("WebDriver HTTP response envelope is malformed") from None
    return _HttpExchange(status=status, content_type=content_type, body=response_body)


def _urllib_exchange(
    *,
    port: int,
    method: str,
    path: str,
    body: bytes | None,
    deadline: float,
    maximum_response_bytes: int,
    opener: urllib.request.OpenerDirector | None = None,
) -> _HttpExchange:
    if opener is None:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
        )
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "Connection": "close",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    try:
        response = opener.open(request, timeout=_remaining(deadline))
    except urllib.error.HTTPError as exc:
        response = exc
    try:
        status = getattr(response, "status", None)
        headers = tuple(response.headers.raw_items())
        if type(status) is not int or not 100 <= status <= 599:
            raise _WorkerError("HTTP status is invalid")
        if (
            len(headers) > _MAX_HEADER_COUNT
            or sum(
                len(name.encode("ascii")) + len(value.encode("utf-8")) for name, value in headers
            )
            > _MAX_HEADER_BYTES
        ):
            raise _WorkerError("HTTP headers exceed bound")
        if response.headers.get_all("Transfer-Encoding"):
            raise _WorkerError("HTTP transfer encoding is unsupported")
        lengths = response.headers.get_all("Content-Length") or []
        content_types = response.headers.get_all("Content-Type") or []
        if len(lengths) != 1 or len(content_types) != 1:
            raise _WorkerError("HTTP response framing is invalid")
        try:
            declared = int(lengths[0])
        except ValueError:
            raise _WorkerError("HTTP response framing is invalid") from None
        if not 0 <= declared <= maximum_response_bytes:
            raise _WorkerError("HTTP response body exceeds bound")
        response_body = response.read(declared + 1)
        if len(response_body) != declared:
            raise _WorkerError("HTTP response body is incomplete")
        content_type = response.headers.get_content_type()
    finally:
        response.close()
    return _HttpExchange(status=status, content_type=content_type, body=response_body)


def _decode_worker_request(value: object) -> tuple[str, str, bytes | None]:
    if not isinstance(value, dict) or set(value) != {"body_base64", "method", "path"}:
        raise _WorkerError("request envelope is invalid")
    method = value["method"]
    path = value["path"]
    encoded_body = value["body_base64"]
    if (
        method not in {"GET", "POST", "DELETE"}
        or not isinstance(path, str)
        or not path.startswith("/")
        or "?" in path
        or "#" in path
        or (encoded_body is not None and not isinstance(encoded_body, str))
    ):
        raise _WorkerError("request envelope is invalid")
    try:
        body = None if encoded_body is None else base64.b64decode(encoded_body, validate=True)
    except ValueError:
        raise _WorkerError("request body framing is invalid") from None
    if body is not None and len(body) > MAX_REQUEST_BYTES:
        raise _WorkerError("request body exceeds bound")
    if not _valid_command_route(method, path) or (method == "POST") != (body is not None):
        raise _WorkerError("request command is invalid")
    return method, path, body


def _valid_command_route(method: str, path: str) -> bool:
    if (method, path) in {("GET", "/status"), ("POST", "/session")}:
        return True
    parts = path.split("/")
    if len(parts) < 3 or parts[:2] != ["", "session"] or not _valid_route_identifier(parts[2]):
        return False
    if len(parts) == 3:
        return method == "DELETE"
    if len(parts) == 4:
        return (method, parts[3]) in {
            ("POST", "timeouts"),
            ("GET", "url"),
            ("POST", "url"),
            ("POST", "refresh"),
            ("POST", "element"),
            ("POST", "elements"),
            ("POST", "actions"),
        }
    if len(parts) == 5:
        return (method == "GET" and parts[3:] == ["element", "active"]) or (method, *parts[3:]) in {
            ("POST", "execute", "sync"),
            ("POST", "execute", "async"),
            ("POST", "window", "rect"),
            ("GET", "alert", "text"),
            ("POST", "alert", "text"),
            ("POST", "alert", "accept"),
            ("POST", "alert", "dismiss"),
        }
    if len(parts) == 6 and parts[3] == "element" and _valid_route_identifier(parts[4]):
        return (method, parts[5]) in {
            ("POST", "click"),
            ("POST", "value"),
            ("GET", "text"),
        }
    return (
        len(parts) == 7
        and method == "GET"
        and parts[3] == "element"
        and _valid_route_identifier(parts[4])
        and parts[5] in {"attribute", "property"}
        and _valid_route_name(parts[6])
    )


def _valid_route_identifier(value: str) -> bool:
    return (
        bool(value)
        and len(value) <= _MAX_IDENTIFIER_BYTES
        and all(
            character.isascii() and (character.isalnum() or character in "-._")
            for character in value
        )
    )


def _valid_route_name(value: str) -> bool:
    return (
        bool(value)
        and len(value) <= _MAX_IDENTIFIER_BYTES
        and all(
            character.isascii() and (character.isalnum() or character in "-._:")
            for character in value
        )
    )


def _strict_json(contents: bytes) -> object:
    def reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def parse_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("non-finite number")
        return parsed

    try:
        return json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=reject_duplicates,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("invalid number")),
            parse_float=parse_float,
        )
    except UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError:
        raise _WorkerError("JSON is malformed") from None


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _WorkerError("HTTP deadline expired")
    return remaining


def _monitor_parent(parent_pid: int, stop: threading.Event) -> None:
    while not stop.wait(_PARENT_POLL_SECONDS):
        if os.getppid() != parent_pid:
            try:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            except OSError:
                os._exit(2)
            os._exit(2)
