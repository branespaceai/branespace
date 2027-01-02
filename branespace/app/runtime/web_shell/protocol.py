"""Private framed protocol for the production Web Shell coordinator."""

from __future__ import annotations

import json
import os
import re
import select
import socket
import struct
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from urllib.parse import urlsplit

WEB_SHELL_CORE_READY_SCHEMA_ID = "branespace.web_shell_core_ready.v1"
WEB_SHELL_CORE_READY_V2_SCHEMA_ID = "branespace.web_shell_core_ready.v2"
WEB_SHELL_SERVER_READY_SCHEMA_ID = "branespace.web_shell_server_ready.v1"
WEB_SHELL_READY_MAX_FRAME_BYTES = 16 * 1024
WEB_SHELL_READY_TIMEOUT_SECONDS = 30.0

_FRAME_HEADER = struct.Struct(">I")
_READY_FIELDS = frozenset(("core_origin", "schema_id", "trusted_launch_url"))
_READY_V2_FIELDS = frozenset(("core_origin", "initial_trusted_launch_url", "schema_id"))
_SERVER_READY_FIELDS = frozenset(("schema_id", "shell_origin"))
_HANDOFF_CODE = re.compile(r"[A-Za-z0-9_-]{43}\Z")


class WebShellProtocolError(RuntimeError):
    """A private launch frame or inherited descriptor was invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class TrustedWebShellLaunch:
    """One secret-bearing URL that must never enter diagnostics or repr output."""

    url: str

    def __repr__(self) -> str:
        return "<trusted Web Shell launch>"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellCoreReady:
    core_origin: str
    trusted_launch: TrustedWebShellLaunch

    def __repr__(self) -> str:
        return f"WebShellCoreReady(core_origin={self.core_origin!r}, trusted_launch=<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellCoreReadyV2:
    core_origin: str
    initial_trusted_launch: TrustedWebShellLaunch | None

    def __repr__(self) -> str:
        state = "<redacted>" if self.initial_trusted_launch is not None else "None"
        return (
            f"WebShellCoreReadyV2(core_origin={self.core_origin!r}, initial_trusted_launch={state})"
        )


@dataclass(frozen=True, slots=True)
class WebShellServerReady:
    shell_origin: str


def send_core_ready_frame(descriptor: int, ready: WebShellCoreReady) -> None:
    """Write one bounded secret-bearing frame, then close the inherited descriptor."""

    payload = _canonical_json_bytes(
        {
            "core_origin": _require_loopback_origin(ready.core_origin, label="Core origin"),
            "schema_id": WEB_SHELL_CORE_READY_SCHEMA_ID,
            "trusted_launch_url": _require_trusted_launch_url(
                ready.trusted_launch.url,
                shell_origin=None,
            ),
        }
    )
    with _ready_writer(descriptor):
        _write_frame(descriptor, payload)


def receive_core_ready_frame(
    descriptor: int,
    *,
    shell_origin: str,
    timeout_seconds: float = WEB_SHELL_READY_TIMEOUT_SECONDS,
) -> WebShellCoreReady:
    """Receive the exact Core-ready frame without including its URL in failures."""

    payload = _receive_frame_and_close(descriptor, timeout_seconds=timeout_seconds)
    value = _parse_object(payload, label="Core ready frame")
    if (
        frozenset(value) != _READY_FIELDS
        or value.get("schema_id") != WEB_SHELL_CORE_READY_SCHEMA_ID
    ):
        raise WebShellProtocolError("Core ready frame shape is invalid.")
    core_origin = _require_loopback_origin(value.get("core_origin"), label="Core origin")
    trusted_url = _require_trusted_launch_url(
        value.get("trusted_launch_url"),
        shell_origin=shell_origin,
    )
    return WebShellCoreReady(
        core_origin=core_origin,
        trusted_launch=TrustedWebShellLaunch(trusted_url),
    )


def send_core_ready_v2_frame(descriptor: int, ready: WebShellCoreReadyV2) -> None:
    """Consume the ready pipe, including on invalid launch data or a lost parent."""

    with _ready_writer(descriptor):
        _write_frame(descriptor, _core_ready_v2_payload(ready))


def _core_ready_v2_payload(ready: WebShellCoreReadyV2) -> bytes:
    launch = ready.initial_trusted_launch
    return _canonical_json_bytes(
        {
            "core_origin": _require_loopback_origin(
                ready.core_origin,
                label="Core origin",
            ),
            "initial_trusted_launch_url": (
                None
                if launch is None
                else _require_trusted_launch_url(launch.url, shell_origin=None)
            ),
            "schema_id": WEB_SHELL_CORE_READY_V2_SCHEMA_ID,
        }
    )


def receive_core_ready_v2_frame(
    descriptor: int,
    *,
    shell_origin: str,
    timeout_seconds: float = WEB_SHELL_READY_TIMEOUT_SECONDS,
) -> WebShellCoreReadyV2:
    payload = _receive_frame_and_close(descriptor, timeout_seconds=timeout_seconds)
    value = _parse_object(payload, label="Core ready frame")
    if (
        frozenset(value) != _READY_V2_FIELDS
        or value.get("schema_id") != WEB_SHELL_CORE_READY_V2_SCHEMA_ID
    ):
        raise WebShellProtocolError("Core ready frame shape is invalid.")
    core_origin = _require_loopback_origin(value.get("core_origin"), label="Core origin")
    raw_launch = value.get("initial_trusted_launch_url")
    if raw_launch is not None:
        raw_launch = _require_trusted_launch_url(raw_launch, shell_origin=shell_origin)
    return WebShellCoreReadyV2(
        core_origin=core_origin,
        initial_trusted_launch=(None if raw_launch is None else TrustedWebShellLaunch(raw_launch)),
    )


def send_shell_ready_frame(descriptor: int, *, shell_origin: str) -> None:
    payload = _canonical_json_bytes(
        {
            "schema_id": WEB_SHELL_SERVER_READY_SCHEMA_ID,
            "shell_origin": _require_loopback_origin(shell_origin, label="Shell origin"),
        }
    )
    with _ready_writer(descriptor):
        _write_frame(descriptor, payload)


def receive_shell_ready_frame(
    descriptor: int,
    *,
    expected_shell_origin: str,
    timeout_seconds: float = WEB_SHELL_READY_TIMEOUT_SECONDS,
) -> WebShellServerReady:
    payload = _receive_frame_and_close(descriptor, timeout_seconds=timeout_seconds)
    value = _parse_object(payload, label="Shell ready frame")
    if (
        frozenset(value) != _SERVER_READY_FIELDS
        or value.get("schema_id") != WEB_SHELL_SERVER_READY_SCHEMA_ID
    ):
        raise WebShellProtocolError("Shell ready frame shape is invalid.")
    shell_origin = _require_loopback_origin(value.get("shell_origin"), label="Shell origin")
    if shell_origin != _require_loopback_origin(expected_shell_origin, label="Shell origin"):
        raise WebShellProtocolError("Shell ready origin differs from the reserved listener.")
    return WebShellServerReady(shell_origin=shell_origin)


def start_parent_death_watcher(
    descriptor: int,
    *,
    request_shutdown: Callable[[], None],
    thread_name: str,
) -> threading.Thread:
    """Request child shutdown when the coordinator's liveness pipe is lost."""

    _require_descriptor(descriptor)
    if not callable(request_shutdown) or not thread_name:
        raise WebShellProtocolError("parent-death watcher configuration is invalid.")
    try:
        os.set_inheritable(descriptor, False)
    except OSError as exc:
        raise WebShellProtocolError("parent-death descriptor is unavailable.") from exc

    def watch() -> None:
        try:
            while True:
                try:
                    os.read(descriptor, 1)
                except InterruptedError:
                    continue
                except OSError:
                    pass
                # The parent never writes. EOF, data or a failed read means custody is lost.
                request_shutdown()
                return
        finally:
            with suppress(OSError):
                os.close(descriptor)

    thread = threading.Thread(target=watch, name=thread_name, daemon=True)
    thread.start()
    return thread


@contextmanager
def _ready_writer(descriptor: int):
    _require_descriptor(descriptor)
    try:
        yield
    finally:
        with suppress(OSError):
            os.close(descriptor)


def _write_frame(descriptor: int, payload: bytes) -> None:
    if not payload or len(payload) > WEB_SHELL_READY_MAX_FRAME_BYTES:
        raise WebShellProtocolError("Web Shell ready frame size is invalid.")
    frame = _FRAME_HEADER.pack(len(payload)) + payload
    try:
        deadline = time.monotonic() + 5.0
        if os.name == "nt":
            os.set_blocking(descriptor, False)
        view = memoryview(frame)
        while view:
            if os.name == "nt" and time.monotonic() >= deadline:
                raise WebShellProtocolError("Web Shell ready frame timed out.")
            try:
                written = os.write(descriptor, view)
            except InterruptedError:
                continue
            except BlockingIOError:
                _wait_windows_pipe(deadline)
                continue
            if written == 0 and os.name == "nt":
                _wait_windows_pipe(deadline)
                continue
            if written <= 0:
                raise WebShellProtocolError("Web Shell ready frame write failed.")
            view = view[written:]
    except OSError as exc:
        raise WebShellProtocolError("Web Shell ready frame write failed.") from exc


def _receive_frame_and_close(descriptor: int, *, timeout_seconds: float) -> bytes:
    _require_descriptor(descriptor)
    if type(timeout_seconds) is not float or not 0.0 < timeout_seconds <= 300.0:
        raise WebShellProtocolError("Web Shell ready timeout is invalid.")
    deadline = time.monotonic() + timeout_seconds
    try:
        if os.name == "nt":
            os.set_blocking(descriptor, False)
        header = _read_exact(descriptor, _FRAME_HEADER.size, deadline=deadline)
        (size,) = _FRAME_HEADER.unpack(header)
        if not 0 < size <= WEB_SHELL_READY_MAX_FRAME_BYTES:
            raise WebShellProtocolError("Web Shell ready frame size is invalid.")
        payload = _read_exact(descriptor, size, deadline=deadline)
        trailing = _read_at_most_one(descriptor, deadline=deadline)
        if trailing:
            raise WebShellProtocolError("Web Shell ready frame has trailing data.")
        return payload
    finally:
        with suppress(OSError):
            os.close(descriptor)


def _read_exact(descriptor: int, size: int, *, deadline: float) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        if os.name == "nt" and time.monotonic() >= deadline:
            raise WebShellProtocolError("Web Shell ready frame timed out.")
        if os.name != "nt":
            _wait_readable(descriptor, deadline=deadline)
        try:
            chunk = os.read(descriptor, remaining)
        except InterruptedError:
            continue
        except BlockingIOError:
            _wait_windows_pipe(deadline)
            continue
        if not chunk:
            raise WebShellProtocolError("Web Shell ready frame ended early.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_at_most_one(descriptor: int, *, deadline: float) -> bytes:
    while True:
        if os.name == "nt" and time.monotonic() >= deadline:
            raise WebShellProtocolError("Web Shell ready frame timed out.")
        if os.name != "nt":
            _wait_readable(descriptor, deadline=deadline)
        try:
            return os.read(descriptor, 1)
        except InterruptedError:
            continue
        except BlockingIOError:
            _wait_windows_pipe(deadline)


def _wait_windows_pipe(deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise WebShellProtocolError("Web Shell ready frame timed out.")
    time.sleep(min(0.01, remaining))


def _wait_readable(descriptor: int, *, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise WebShellProtocolError("Web Shell ready frame timed out.")
    try:
        readable, _, _ = select.select((descriptor,), (), (), remaining)
    except (OSError, ValueError) as exc:
        raise WebShellProtocolError("Web Shell ready descriptor is unavailable.") from exc
    if not readable:
        raise WebShellProtocolError("Web Shell ready frame timed out.")


def _require_descriptor(descriptor: int) -> None:
    if type(descriptor) is not int or descriptor < 3:
        raise WebShellProtocolError("Web Shell inherited descriptor is invalid.")
    try:
        os.fstat(descriptor)
    except OSError as exc:
        raise WebShellProtocolError("Web Shell inherited descriptor is unavailable.") from exc


def _parse_object(contents: bytes, *, label: str) -> dict[str, object]:
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise WebShellProtocolError(f"{label} is not strict JSON.") from exc
    if type(value) is not dict or contents != _canonical_json_bytes(value):
        raise WebShellProtocolError(f"{label} is not canonical JSON.")
    return value


def _canonical_json_bytes(value: Mapping[str, object]) -> bytes:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (RecursionError, TypeError, UnicodeError, ValueError) as exc:
        raise WebShellProtocolError("Web Shell ready frame is not encodable.") from exc


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> object:
    raise ValueError(f"unsupported JSON number: {value}")


def _require_loopback_origin(value: object, *, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise WebShellProtocolError(f"{label} is invalid.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise WebShellProtocolError(f"{label} is invalid.") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 1 <= port <= 65535
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise WebShellProtocolError(f"{label} is invalid.")
    return f"http://127.0.0.1:{port}"


def _require_trusted_launch_url(value: object, *, shell_origin: str | None) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise WebShellProtocolError("trusted Web Shell launch URL is invalid.")
    try:
        parsed = urlsplit(value)
        origin = _require_loopback_origin(
            f"{parsed.scheme}://{parsed.netloc}",
            label="trusted Web Shell launch origin",
        )
    except (ValueError, WebShellProtocolError) as exc:
        raise WebShellProtocolError("trusted Web Shell launch URL is invalid.") from exc
    fragment_parts = parsed.fragment.split("&")
    if len(fragment_parts) != 2:
        raise WebShellProtocolError("trusted Web Shell launch URL is invalid.")
    handoffs: dict[str, str] = {}
    for part in fragment_parts:
        name, separator, handoff = part.partition("=")
        if (
            separator != "="
            or name in handoffs
            or name not in {"branespace_handoff", "branespace_presenter_handoff"}
            or _HANDOFF_CODE.fullmatch(handoff) is None
        ):
            raise WebShellProtocolError("trusted Web Shell launch URL is invalid.")
        handoffs[name] = handoff
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or set(handoffs) != {"branespace_handoff", "branespace_presenter_handoff"}
        or handoffs["branespace_handoff"] == handoffs["branespace_presenter_handoff"]
    ):
        raise WebShellProtocolError("trusted Web Shell launch URL is invalid.")
    if shell_origin is not None and origin != _require_loopback_origin(
        shell_origin,
        label="Shell origin",
    ):
        raise WebShellProtocolError("trusted Web Shell launch origin differs.")
    return value


CORE_RECORD_PREPARATION_EXIT_CODE = 78
MAX_RECORD_PREPARATION_BYTES = 4096
_RECORD_PREPARATION_HEADER = struct.Struct("!I")


class RecordPreparationHandoffUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Native record preparation needs attention; the launch stopped.")


def send_record_preparation(channel, intent):
    """Publish once after graceful Core settlement, with a finite write budget."""
    from branespace.app.services.extensions.management.lifecycle.record_handoff import (
        RecordPreparationIntent,
    )

    try:
        if type(intent) is not RecordPreparationIntent:
            raise ValueError
        raw = _encode_record_preparation(intent.to_payload())
        if not 0 < len(raw) <= MAX_RECORD_PREPARATION_BYTES:
            raise ValueError
        channel.settimeout(1.0)
        channel.sendall(_RECORD_PREPARATION_HEADER.pack(len(raw)) + raw)
        channel.shutdown(socket.SHUT_WR)
    except (OSError, TypeError, ValueError) as error:
        raise RecordPreparationHandoffUnavailable() from error
    finally:
        channel.close()


def receive_record_preparation(child):
    """Consume only the exact exited child; EOF and canonical closed JSON are required."""
    from branespace.app.services.extensions.management.lifecycle.record_handoff import (
        RecordPreparationIntent,
    )

    if child.role != "Core" or child.process.poll() != CORE_RECORD_PREPARATION_EXIT_CODE:
        raise RecordPreparationHandoffUnavailable()
    channel, child.record_preparation = child.record_preparation, None
    if channel is None:
        raise RecordPreparationHandoffUnavailable()
    try:
        channel.settimeout(1.0)
        (size,) = _RECORD_PREPARATION_HEADER.unpack(
            _read_record_preparation_exact(channel, _RECORD_PREPARATION_HEADER.size)
        )
        if not 0 < size <= MAX_RECORD_PREPARATION_BYTES:
            raise ValueError
        raw = _read_record_preparation_exact(channel, size)
        if channel.recv(1):
            raise ValueError
        payload = json.loads(raw)
        if _encode_record_preparation(payload) != raw:
            raise ValueError
        return RecordPreparationIntent.from_payload(payload)
    except (OSError, TypeError, ValueError) as error:
        raise RecordPreparationHandoffUnavailable() from error
    finally:
        channel.close()


def _encode_record_preparation(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read_record_preparation_exact(channel, size):
    parts = []
    while size:
        part = channel.recv(size)
        if not part:
            raise ValueError
        parts.append(part)
        size -= len(part)
    return b"".join(parts)
