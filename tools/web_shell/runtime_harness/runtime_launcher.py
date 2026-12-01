"""Retained direct-launcher custody for installed Web Shell acceptance."""

from __future__ import annotations

import base64
import os
import select
import signal
import socket
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import BinaryIO
from urllib.parse import SplitResult, urlsplit, urlunsplit

from tools.release_foundation import _process_custody as _custody
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

LAUNCH_TIMEOUT_SECONDS = 45.0
PROCESS_CLEANUP_SECONDS = 8.0
LISTENER_CLEANUP_SECONDS = 12.0
MAX_LAUNCH_LINE_BYTES = 2_048
_COMMAND_HANDOFF = "branespace_handoff"
_PRESENTER_HANDOFF = "branespace_presenter_handoff"
_BASE64URL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


@dataclass(frozen=True, slots=True, repr=False)
class TrustedLaunch:
    """One private launch URL; its representation never exposes credentials."""

    _url: str = field(repr=False)
    origin: str
    command_handoff: str = field(repr=False)
    presenter_handoff: str = field(repr=False)

    @classmethod
    def parse(cls, value: str) -> TrustedLaunch:
        if type(value) is not str or not value or value != value.strip():
            raise WebShellAcceptanceError("installed Web Shell launch was invalid")
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError as exc:
            raise WebShellAcceptanceError("installed Web Shell launch was invalid") from exc
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or port is None
            or not 1 <= port <= 65_535
            or parsed.netloc != f"127.0.0.1:{port}"
            or parsed.path != "/"
            or parsed.query
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise WebShellAcceptanceError("installed Web Shell launch was invalid")
        entries = parsed.fragment.split("&")
        if len(entries) != 2:
            raise WebShellAcceptanceError("installed Web Shell launch was invalid")
        fields: dict[str, str] = {}
        for entry in entries:
            if entry.count("=") != 1:
                raise WebShellAcceptanceError("installed Web Shell launch was invalid")
            name, item = entry.split("=", 1)
            if name in fields or name not in {_COMMAND_HANDOFF, _PRESENTER_HANDOFF}:
                raise WebShellAcceptanceError("installed Web Shell launch was invalid")
            if not _is_canonical_base64url_32(item):
                raise WebShellAcceptanceError("installed Web Shell launch was invalid")
            fields[name] = item
        command = fields.get(_COMMAND_HANDOFF)
        presenter = fields.get(_PRESENTER_HANDOFF)
        if command is None or presenter is None or command == presenter:
            raise WebShellAcceptanceError("installed Web Shell launch was invalid")
        return cls(
            _url=value,
            origin=f"http://127.0.0.1:{port}",
            command_handoff=command,
            presenter_handoff=presenter,
        )

    def url(self, *, path: str = "/") -> str:
        if not path.startswith("/") or "?" in path or "#" in path:
            raise WebShellAcceptanceError("Web Shell browser path was invalid")
        parsed = urlsplit(self._url)
        return urlunsplit((parsed.scheme, parsed.netloc, path, "", parsed.fragment))

    def plain_url(self, *, path: str = "/") -> str:
        if not path.startswith("/") or "?" in path or "#" in path:
            raise WebShellAcceptanceError("Web Shell browser path was invalid")
        return f"{self.origin}{path}"

    def fragment(self) -> str:
        return urlsplit(self._url).fragment

    def __repr__(self) -> str:
        return "TrustedLaunch(url=<redacted>)"


def _is_canonical_base64url_32(value: str) -> bool:
    if len(value) != 43 or any(character not in _BASE64URL for character in value):
        return False
    try:
        decoded = base64.urlsafe_b64decode(value + "=")
    except ValueError, TypeError:
        return False
    return (
        len(decoded) == 32
        and base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=") == value
    )


def require_process_support() -> None:
    try:
        _custody.require_suspension_support(label="installed Web Shell launcher")
    except ReleaseValidationError:
        raise WebShellAcceptanceError(
            "installed Web Shell launcher custody is unavailable"
        ) from None


def read_launch_line(process: subprocess.Popen[bytes], *, stream: BinaryIO) -> str:
    if stream is None:
        raise WebShellAcceptanceError("installed Web Shell launch output is unavailable")
    deadline = time.monotonic() + LAUNCH_TIMEOUT_SECONDS
    contents = bytearray()
    while b"\n" not in contents:
        if observe_process(process) is not None:
            raise WebShellAcceptanceError("installed Web Shell exited before launch")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise WebShellAcceptanceError("installed Web Shell launch timed out")
        readable, _, _ = select.select((stream.fileno(),), (), (), remaining)
        if not readable:
            raise WebShellAcceptanceError("installed Web Shell launch timed out")
        chunk = os.read(stream.fileno(), min(512, MAX_LAUNCH_LINE_BYTES + 1 - len(contents)))
        if not chunk:
            raise WebShellAcceptanceError("installed Web Shell launch output ended early")
        contents.extend(chunk)
        if len(contents) > MAX_LAUNCH_LINE_BYTES:
            raise WebShellAcceptanceError("installed Web Shell launch output is oversized")
    line, trailing = bytes(contents).split(b"\n", 1)
    if trailing or not line:
        raise WebShellAcceptanceError("installed Web Shell launch output is invalid")
    try:
        return line.decode("ascii")
    except UnicodeDecodeError as exc:
        raise WebShellAcceptanceError("installed Web Shell launch output is invalid") from exc


def observe_process(process: subprocess.Popen[bytes]) -> _custody.RetainedLeader | None:
    try:
        return _custody.observe_leader(process, label="installed Web Shell launcher")
    except ReleaseValidationError:
        raise WebShellAcceptanceError("installed Web Shell launcher custody was lost") from None


def wait_for_process(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
) -> _custody.RetainedLeader | None:
    while True:
        leader = observe_process(process)
        if leader is not None:
            return leader
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(_custody.PROCESS_CUSTODY_POLL_SECONDS, remaining))


def stop_process(process: subprocess.Popen[bytes]) -> _custody.RetainedLeader:
    """Settle the launcher but retain its leader until dependent checks finish."""

    leader = observe_process(process)
    if leader is not None:
        return leader
    leader = _signal_and_wait(process, signal.SIGTERM)
    if leader is not None:
        return leader
    leader = _signal_and_wait(process, signal.SIGKILL)
    if leader is None:
        raise WebShellAcceptanceError("installed launcher cleanup timed out")
    return leader


def finish_process(
    process: subprocess.Popen[bytes],
    *,
    leader: _custody.RetainedLeader,
) -> int:
    """Prove the retained launcher group empty, then reap its leader exactly once."""

    try:
        return_code, descendant = _custody.complete_process(
            process,
            leader=leader,
            label="installed Web Shell launcher",
        )
    except ReleaseValidationError:
        raise WebShellAcceptanceError("installed launcher cleanup failed") from None
    finally:
        if process.stdout is not None:
            with suppress(OSError):
                process.stdout.close()
    if descendant:
        raise WebShellAcceptanceError("installed launcher child survived cleanup")
    return return_code


def require_listener_closed(launch: TrustedLaunch) -> None:
    require_origin_closed(launch.origin)


def require_origin_closed(origin: str) -> None:
    parsed: SplitResult = urlsplit(origin)
    port = parsed.port
    if port is None:
        raise WebShellAcceptanceError("installed Web Shell listener was invalid")
    deadline = time.monotonic() + LISTENER_CLEANUP_SECONDS
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return
        if time.monotonic() >= deadline:
            raise WebShellAcceptanceError("installed Web Shell listener survived cleanup")
        time.sleep(0.05)


def _signal_and_wait(
    process: subprocess.Popen[bytes],
    signal_number: int,
) -> _custody.RetainedLeader | None:
    try:
        os.killpg(process.pid, signal_number)
    except ProcessLookupError, PermissionError:
        leader = observe_process(process)
        if leader is not None:
            return leader
        raise WebShellAcceptanceError("installed Web Shell launcher custody was lost") from None
    except OSError as exc:
        raise WebShellAcceptanceError("installed launcher cleanup failed") from exc
    return wait_for_process(
        process,
        deadline=time.monotonic() + PROCESS_CLEANUP_SECONDS,
    )


__all__ = (
    "TrustedLaunch",
    "finish_process",
    "observe_process",
    "read_launch_line",
    "require_listener_closed",
    "require_origin_closed",
    "require_process_support",
    "stop_process",
    "wait_for_process",
)
