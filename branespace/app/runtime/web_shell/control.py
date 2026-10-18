"""OS-user-protected control protocol for one installed Web Shell runtime."""

from __future__ import annotations

import json
import os
import re
import socket
import stat
import struct
from collections.abc import Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID, uuid4

from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch
from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .windows_control import (
    WindowsControlChannel,
    WindowsControlListener,
    connect_windows_control,
)

WEB_SHELL_CONTROL_SOCKET_FILENAME = "installed-runtime.sock"
WEB_SHELL_CONTROL_MAX_FRAME_BYTES = 16 * 1024
WEB_SHELL_CONTROL_TIMEOUT_SECONDS = 2.0
WEB_SHELL_CONTROL_REQUEST_SCHEMA = "branespace.web_shell_control_request.v1"
WEB_SHELL_CONTROL_RESULT_SCHEMA = "branespace.web_shell_control_result.v1"
WEB_SHELL_CORE_CONTROL_REQUEST_SCHEMA = "branespace.web_shell_core_control_request.v1"
WEB_SHELL_CORE_CONTROL_RESULT_SCHEMA = "branespace.web_shell_core_control_result.v1"
WEB_SHELL_CONTROL_VERSION = 1
WEB_SHELL_CONTROL_BROWSER_TARGETS = (
    "default",
    "safari",
    "chrome",
    "firefox",
    "edge",
)

WebShellControlOperation = Literal[
    "open",
    "pair",
    "status",
    "shutdown",
    "origin_rebind",
]
WebShellCoreControlOperation = Literal["pair", "revoke_origin"]

_PUBLIC_OPERATIONS = frozenset(("open", "pair", "status", "shutdown", "origin_rebind"))
_CORE_OPERATIONS = frozenset(("pair", "revoke_origin"))
_PUBLIC_ERROR_CODES = frozenset(
    ("core_unavailable", "operation_unavailable", "recovery_marker_unavailable")
)
_CORE_ERROR_CODES = frozenset(("operation_unavailable",))
_FRAME_HEADER = struct.Struct(">I")
_REQUEST_FIELDS = frozenset(
    (
        "confirm_origin_rebind",
        "operation",
        "request_id",
        "schema",
        "target_browser",
        "version",
    )
)
_RESULT_FIELDS = frozenset(
    (
        "error_code",
        "expires_at",
        "operation",
        "pairing_launch_id",
        "request_id",
        "revoked_binding_count",
        "schema",
        "shell_origin",
        "state",
        "trusted_launch_url",
        "version",
    )
)
_CORE_REQUEST_FIELDS = frozenset(("operation", "request_id", "schema", "version"))
_CORE_RESULT_FIELDS = frozenset(
    (
        "error_code",
        "expires_at",
        "operation",
        "pairing_launch_id",
        "request_id",
        "revoked_binding_count",
        "schema",
        "state",
        "trusted_launch_url",
        "version",
    )
)


class WebShellControlError(RuntimeError):
    """A control request or protected transport was invalid."""


class WebShellControlUnavailableError(WebShellControlError):
    """No valid running installed runtime accepted the request."""


@dataclass(frozen=True, slots=True)
class WebShellControlRequest:
    request_id: str
    operation: WebShellControlOperation
    target_browser: str = ""
    confirm_origin_rebind: bool = False

    def __post_init__(self) -> None:
        _uuid(self.request_id)
        if self.operation not in _PUBLIC_OPERATIONS:
            raise WebShellControlError("Web Shell control operation is unsupported.")
        if type(self.confirm_origin_rebind) is not bool:
            raise WebShellControlError("Web Shell control confirmation is invalid.")
        if self.operation == "pair":
            if self.target_browser not in WEB_SHELL_CONTROL_BROWSER_TARGETS:
                raise WebShellControlError("Web Shell browser target is invalid.")
        elif self.target_browser != "":
            raise WebShellControlError("Web Shell browser target is invalid.")
        if (self.operation == "origin_rebind") != self.confirm_origin_rebind:
            raise WebShellControlError("Web Shell origin-rebind confirmation is invalid.")

    @classmethod
    def create(
        cls,
        operation: WebShellControlOperation,
        *,
        target_browser: str = "",
        confirm_origin_rebind: bool = False,
    ) -> WebShellControlRequest:
        return cls(
            request_id=str(uuid4()),
            operation=operation,
            target_browser=target_browser,
            confirm_origin_rebind=confirm_origin_rebind,
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": WEB_SHELL_CONTROL_REQUEST_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
            "target_browser": self.target_browser,
            "confirm_origin_rebind": self.confirm_origin_rebind,
        }

    @classmethod
    def from_payload(cls, payload: object) -> WebShellControlRequest:
        exact = _exact_payload(
            payload,
            fields=_REQUEST_FIELDS,
            schema=WEB_SHELL_CONTROL_REQUEST_SCHEMA,
        )
        try:
            return cls(
                request_id=exact["request_id"],
                operation=exact["operation"],
                target_browser=exact["target_browser"],
                confirm_origin_rebind=exact["confirm_origin_rebind"],
            )
        except (TypeError, WebShellControlError) as exc:
            raise WebShellControlError("Web Shell control request is invalid.") from exc


@dataclass(frozen=True, slots=True, repr=False)
class WebShellControlResult:
    request_id: str
    operation: WebShellControlOperation
    state: Literal["ok", "error"]
    shell_origin: str
    trusted_launch: TrustedWebShellLaunch | None = field(default=None, repr=False)
    pairing_launch_id: str | None = None
    expires_at: str | None = None
    revoked_binding_count: int = 0
    error_code: str | None = None

    def __post_init__(self) -> None:
        _uuid(self.request_id)
        if self.operation not in _PUBLIC_OPERATIONS or self.state not in {"ok", "error"}:
            raise WebShellControlError("Web Shell control result is invalid.")
        shell_origin = _loopback_origin(self.shell_origin)
        _result_material(
            operation=self.operation,
            state=self.state,
            trusted_launch=self.trusted_launch,
            pairing_launch_id=self.pairing_launch_id,
            expires_at=self.expires_at,
            revoked_binding_count=self.revoked_binding_count,
            error_code=self.error_code,
            allowed_error_codes=_PUBLIC_ERROR_CODES,
        )
        if self.trusted_launch is not None:
            launch = urlsplit(self.trusted_launch.url)
            if f"{launch.scheme}://{launch.netloc}" != shell_origin:
                raise WebShellControlError(
                    "trusted Web Shell launch origin does not match the installed runtime."
                )

    def __repr__(self) -> str:
        return (
            "WebShellControlResult("
            f"request_id={self.request_id!r}, operation={self.operation!r}, "
            f"state={self.state!r}, shell_origin={self.shell_origin!r}, "
            "trusted_launch=<redacted>)"
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": WEB_SHELL_CONTROL_RESULT_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
            "state": self.state,
            "shell_origin": self.shell_origin,
            "trusted_launch_url": (
                None if self.trusted_launch is None else self.trusted_launch.url
            ),
            "pairing_launch_id": self.pairing_launch_id,
            "expires_at": self.expires_at,
            "revoked_binding_count": self.revoked_binding_count,
            "error_code": self.error_code,
        }

    @classmethod
    def from_payload(cls, payload: object) -> WebShellControlResult:
        exact = _exact_payload(
            payload,
            fields=_RESULT_FIELDS,
            schema=WEB_SHELL_CONTROL_RESULT_SCHEMA,
        )
        launch_url = exact["trusted_launch_url"]
        try:
            return cls(
                request_id=exact["request_id"],
                operation=exact["operation"],
                state=exact["state"],
                shell_origin=exact["shell_origin"],
                trusted_launch=(
                    None
                    if launch_url is None
                    else TrustedWebShellLaunch(_trusted_launch_url(launch_url))
                ),
                pairing_launch_id=exact["pairing_launch_id"],
                expires_at=exact["expires_at"],
                revoked_binding_count=exact["revoked_binding_count"],
                error_code=exact["error_code"],
            )
        except (TypeError, WebShellControlError) as exc:
            raise WebShellControlError("Web Shell control result is invalid.") from exc


@dataclass(frozen=True, slots=True)
class WebShellCoreControlRequest:
    request_id: str
    operation: WebShellCoreControlOperation

    def __post_init__(self) -> None:
        _uuid(self.request_id)
        if self.operation not in _CORE_OPERATIONS:
            raise WebShellControlError("Core control operation is unsupported.")

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": WEB_SHELL_CORE_CONTROL_REQUEST_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
        }

    @classmethod
    def from_payload(cls, payload: object) -> WebShellCoreControlRequest:
        exact = _exact_payload(
            payload,
            fields=_CORE_REQUEST_FIELDS,
            schema=WEB_SHELL_CORE_CONTROL_REQUEST_SCHEMA,
        )
        try:
            return cls(
                request_id=exact["request_id"],
                operation=exact["operation"],
            )
        except (TypeError, WebShellControlError) as exc:
            raise WebShellControlError("Core control request is invalid.") from exc


@dataclass(frozen=True, slots=True, repr=False)
class WebShellCoreControlResult:
    request_id: str
    operation: WebShellCoreControlOperation
    state: Literal["ok", "error"]
    trusted_launch: TrustedWebShellLaunch | None = field(default=None, repr=False)
    pairing_launch_id: str | None = None
    expires_at: str | None = None
    revoked_binding_count: int = 0
    error_code: str | None = None

    def __post_init__(self) -> None:
        _uuid(self.request_id)
        if self.operation not in _CORE_OPERATIONS or self.state not in {"ok", "error"}:
            raise WebShellControlError("Core control result is invalid.")
        _result_material(
            operation=("pair" if self.operation == "pair" else "origin_rebind"),
            state=self.state,
            trusted_launch=self.trusted_launch,
            pairing_launch_id=self.pairing_launch_id,
            expires_at=self.expires_at,
            revoked_binding_count=self.revoked_binding_count,
            error_code=self.error_code,
            allowed_error_codes=_CORE_ERROR_CODES,
        )

    def __repr__(self) -> str:
        return (
            "WebShellCoreControlResult("
            f"request_id={self.request_id!r}, operation={self.operation!r}, "
            f"state={self.state!r}, trusted_launch=<redacted>)"
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": WEB_SHELL_CORE_CONTROL_RESULT_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
            "state": self.state,
            "trusted_launch_url": (
                None if self.trusted_launch is None else self.trusted_launch.url
            ),
            "pairing_launch_id": self.pairing_launch_id,
            "expires_at": self.expires_at,
            "revoked_binding_count": self.revoked_binding_count,
            "error_code": self.error_code,
        }

    @classmethod
    def from_payload(cls, payload: object) -> WebShellCoreControlResult:
        exact = _exact_payload(
            payload,
            fields=_CORE_RESULT_FIELDS,
            schema=WEB_SHELL_CORE_CONTROL_RESULT_SCHEMA,
        )
        launch_url = exact["trusted_launch_url"]
        try:
            return cls(
                request_id=exact["request_id"],
                operation=exact["operation"],
                state=exact["state"],
                trusted_launch=(
                    None
                    if launch_url is None
                    else TrustedWebShellLaunch(_trusted_launch_url(launch_url))
                ),
                pairing_launch_id=exact["pairing_launch_id"],
                expires_at=exact["expires_at"],
                revoked_binding_count=exact["revoked_binding_count"],
                error_code=exact["error_code"],
            )
        except (TypeError, WebShellControlError) as exc:
            raise WebShellControlError("Core control result is invalid.") from exc


# This channel coordinates reversible intake only. These digests bind an exact
# installation-owner selection; they are not evidence of verified release bytes.
_UPDATE_REQUEST_SCHEMA = "branespace.web_shell_update_request.v1"
_UPDATE_RESULT_SCHEMA = "branespace.web_shell_update_result.v1"
_UPDATE_FIELDS = frozenset(
    (
        "schema",
        "version",
        "request_id",
        "operation",
        "generation_id",
        "update_id",
        "selection_digest",
    )
)
_UPDATE_OPERATIONS = frozenset(("inspect_update", "prepare_update", "cancel_update", "stop_update"))
_UPDATE_STATES = frozenset(
    (
        "idle",
        "preparing",
        "ready",
        "stopping",
        "stopped",
        "postponed",
        "cancelling",
        "cancelled",
        "unavailable",
    )
)


def _update_binding(update_id, digest):
    if update_id == "" and digest == "":
        return
    _uuid(update_id)
    if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise WebShellControlError("Update selection is invalid.")


@dataclass(frozen=True, slots=True)
class WebShellUpdateRequest:
    request_id: str
    operation: str
    generation_id: str = ""
    update_id: str = ""
    selection_digest: str = ""

    def __post_init__(self):
        _uuid(self.request_id)
        if self.operation not in _UPDATE_OPERATIONS:
            raise WebShellControlError("Update operation is invalid.")
        _update_binding(self.update_id, self.selection_digest)
        if self.operation != "inspect_update" or self.update_id or self.generation_id:
            _uuid(self.generation_id)
            _uuid(self.update_id)

    def to_payload(self):
        return {
            "schema": _UPDATE_REQUEST_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
            "generation_id": self.generation_id,
            "update_id": self.update_id,
            "selection_digest": self.selection_digest,
        }

    @classmethod
    def from_payload(cls, payload):
        exact = _exact_payload(payload, fields=_UPDATE_FIELDS, schema=_UPDATE_REQUEST_SCHEMA)
        try:
            return cls(
                **{key: value for key, value in exact.items() if key not in {"schema", "version"}}
            )
        except TypeError, ValueError:
            raise WebShellControlError("Update request is invalid.") from None


@dataclass(frozen=True, slots=True)
class WebShellUpdateResult:
    request_id: str
    operation: str
    generation_id: str
    update_id: str
    selection_digest: str
    state: str

    def __post_init__(self):
        _uuid(self.request_id)
        if self.operation not in _UPDATE_OPERATIONS or self.state not in _UPDATE_STATES:
            raise WebShellControlError("Update response is invalid.")
        _update_binding(self.update_id, self.selection_digest)
        if self.operation == "cancel_update" and self.state not in {
            "cancelling",
            "cancelled",
            "postponed",
            "unavailable",
        }:
            raise WebShellControlError("Update cancellation response is invalid.")
        if self.operation == "stop_update" and self.state not in {
            "stopping",
            "stopped",
            "unavailable",
        }:
            raise WebShellControlError("Update shutdown response is invalid.")
        if self.generation_id or self.state != "unavailable":
            _uuid(self.generation_id)
        if self.state == "idle":
            if self.operation != "inspect_update" or self.update_id:
                raise WebShellControlError("Update idle response is invalid.")
        elif self.state != "unavailable":
            _uuid(self.update_id)

    @classmethod
    def for_request(cls, request, *, generation_id="", state):
        return cls(
            request.request_id,
            request.operation,
            generation_id,
            request.update_id,
            request.selection_digest,
            state,
        )

    def to_payload(self):
        return {
            "schema": _UPDATE_RESULT_SCHEMA,
            "version": WEB_SHELL_CONTROL_VERSION,
            "request_id": self.request_id,
            "operation": self.operation,
            "generation_id": self.generation_id,
            "update_id": self.update_id,
            "selection_digest": self.selection_digest,
            "state": self.state,
        }

    @classmethod
    def from_payload(cls, payload):
        exact = _exact_payload(
            payload, fields=_UPDATE_FIELDS | {"state"}, schema=_UPDATE_RESULT_SCHEMA
        )
        try:
            return cls(
                **{key: value for key, value in exact.items() if key not in {"schema", "version"}}
            )
        except TypeError, ValueError:
            raise WebShellControlError("Update response is invalid.") from None

    def require_response_to(self, request):
        if self.request_id != request.request_id or self.operation != request.operation:
            raise WebShellControlError("Update response does not match its request.")
        if request.update_id and (
            self.update_id != request.update_id
            or self.selection_digest != request.selection_digest
            or (self.state != "unavailable" and self.generation_id != request.generation_id)
        ):
            raise WebShellControlError("Update response selection changed.")


def decode_control_request(payload, *, core=False):
    if type(payload) is dict and payload.get("schema") == _UPDATE_REQUEST_SCHEMA:
        return WebShellUpdateRequest.from_payload(payload)
    return (WebShellCoreControlRequest if core else WebShellControlRequest).from_payload(payload)


@dataclass(slots=True)
class InstalledRuntimeControlListener:
    socket: socket.socket
    path: Path
    device: int
    inode: int

    def close(self) -> None:
        self.socket.close()
        try:
            status = self.path.lstat()
            if stat.S_ISSOCK(status.st_mode) and (status.st_dev, status.st_ino) == (
                self.device,
                self.inode,
            ):
                self.path.unlink()
        except FileNotFoundError:
            pass


RuntimeControlListener = InstalledRuntimeControlListener | WindowsControlListener
ControlChannel = socket.socket | WindowsControlChannel


def installed_runtime_control_path(home: Path) -> Path:
    """Validate the native socket address without creating an instance."""
    path = resolve_home(home) / "config" / WEB_SHELL_CONTROL_SOCKET_FILENAME
    if os.name != "nt" and len(os.fsencode(path)) > 103:
        raise WebShellControlError("installed runtime control path is too long.")
    return path


def bind_installed_runtime_control(home: Path) -> RuntimeControlListener:
    """Bind private native control while the caller holds the runtime lock."""

    if os.name == "nt":
        try:
            return WindowsControlListener(ensure_home(home))
        except (OSError, CoreStorageUnavailable) as exc:
            raise WebShellControlError("installed runtime control is unavailable.") from exc
    if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
        raise WebShellControlError("installed runtime control is unsupported.")
    path = installed_runtime_control_path(home)
    ensure_home(home)
    try:
        prior = path.lstat()
    except FileNotFoundError:
        prior = None
    if prior is not None:
        if (
            not stat.S_ISSOCK(prior.st_mode)
            or hasattr(os, "getuid")
            and prior.st_uid != os.getuid()
        ):
            raise WebShellControlError("installed runtime control path is invalid.")
        path.unlink()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.set_inheritable(False)
        listener.bind(os.fspath(path))
        os.chmod(path, 0o600, follow_symlinks=False)
        listener.listen(4)
        listener.settimeout(0.2)
        status = path.lstat()
        if (
            not stat.S_ISSOCK(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or hasattr(os, "getuid")
            and status.st_uid != os.getuid()
        ):
            raise WebShellControlError("installed runtime control custody is invalid.")
        return InstalledRuntimeControlListener(
            socket=listener,
            path=path,
            device=status.st_dev,
            inode=status.st_ino,
        )
    except BaseException:
        listener.close()
        with suppress(FileNotFoundError):
            path.unlink()
        raise


def request_installed_runtime_control(
    home: Path,
    request: WebShellControlRequest | WebShellUpdateRequest,
    *,
    timeout_seconds: float = WEB_SHELL_CONTROL_TIMEOUT_SECONDS,
) -> WebShellControlResult | WebShellUpdateResult:
    if type(request) not in {WebShellControlRequest, WebShellUpdateRequest}:
        raise WebShellControlError("Web Shell control request is invalid.")
    try:
        with _connect_control(resolve_home(home), _timeout(timeout_seconds)) as client:
            send_control_payload(client, request.to_payload())
            decoder = (
                WebShellUpdateResult
                if type(request) is WebShellUpdateRequest
                else WebShellControlResult
            )
            result = decoder.from_payload(receive_control_payload(client))
            if type(result) is WebShellUpdateResult:
                result.require_response_to(request)
    except (OSError, WebShellControlError, CoreStorageUnavailable) as exc:
        raise WebShellControlUnavailableError(
            "installed Web Shell runtime control is unavailable."
        ) from exc
    if result.request_id != request.request_id or result.operation != request.operation:
        raise WebShellControlUnavailableError(
            "installed Web Shell runtime control response is invalid."
        )
    return result


@contextmanager
def _connect_control(home: Path, timeout: float):
    if os.name == "nt":
        with connect_windows_control(home, timeout) as client:
            yield client
        return
    if os.name != "posix" or not hasattr(socket, "AF_UNIX"):
        raise WebShellControlError("installed runtime control is unsupported.")
    path = home / "config" / WEB_SHELL_CONTROL_SOCKET_FILENAME
    _require_private_control_path(path)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(os.fspath(path))
        yield client


def send_control_payload(channel: ControlChannel, payload: Mapping[str, object]) -> None:
    raw = _canonical_json_bytes(payload)
    if not raw or len(raw) > WEB_SHELL_CONTROL_MAX_FRAME_BYTES:
        raise WebShellControlError("Web Shell control frame size is invalid.")
    try:
        channel.sendall(_FRAME_HEADER.pack(len(raw)) + raw)
    except OSError as exc:
        raise WebShellControlError("Web Shell control frame write failed.") from exc


def receive_control_payload(channel: ControlChannel) -> dict[str, object]:
    try:
        header = _receive_exact(channel, _FRAME_HEADER.size)
        (size,) = _FRAME_HEADER.unpack(header)
        if not 0 < size <= WEB_SHELL_CONTROL_MAX_FRAME_BYTES:
            raise WebShellControlError("Web Shell control frame size is invalid.")
        raw = _receive_exact(channel, size)
    except OSError as exc:
        raise WebShellControlError("Web Shell control frame read failed.") from exc
    return _parse_object(raw)


def _receive_exact(channel: ControlChannel, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = channel.recv(remaining)
        if not chunk:
            raise WebShellControlError("Web Shell control frame ended early.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _parse_object(raw: bytes) -> dict[str, object]:
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_number,
            parse_float=_reject_number,
        )
    except (RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise WebShellControlError("Web Shell control frame is not strict JSON.") from exc
    if type(value) is not dict or raw != _canonical_json_bytes(value):
        raise WebShellControlError("Web Shell control frame is not canonical JSON.")
    return value


def _canonical_json_bytes(value: Mapping[str, object]) -> bytes:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
    except (RecursionError, TypeError, UnicodeError, ValueError) as exc:
        raise WebShellControlError("Web Shell control frame is not encodable.") from exc


def _exact_payload(
    payload: object,
    *,
    fields: frozenset[str],
    schema: str,
) -> dict[str, object]:
    if (
        type(payload) is not dict
        or frozenset(payload) != fields
        or payload.get("schema") != schema
        or type(payload.get("version")) is not int
        or payload.get("version") != WEB_SHELL_CONTROL_VERSION
    ):
        raise WebShellControlError("Web Shell control payload is invalid.")
    return dict(payload)


def _result_material(
    *,
    operation: str,
    state: str,
    trusted_launch: TrustedWebShellLaunch | None,
    pairing_launch_id: str | None,
    expires_at: str | None,
    revoked_binding_count: int,
    error_code: str | None,
    allowed_error_codes: frozenset[str],
) -> None:
    if type(revoked_binding_count) is not int or not 0 <= revoked_binding_count <= 16:
        raise WebShellControlError("Web Shell control result is invalid.")
    if state == "error":
        if (
            type(error_code) is not str
            or error_code not in allowed_error_codes
            or trusted_launch is not None
            or pairing_launch_id is not None
            or expires_at is not None
            or revoked_binding_count != 0
        ):
            raise WebShellControlError("Web Shell control error result is invalid.")
        return
    if error_code is not None:
        raise WebShellControlError("Web Shell control result is invalid.")
    if operation == "pair":
        if (
            type(trusted_launch) is not TrustedWebShellLaunch
            or pairing_launch_id is None
            or expires_at is None
        ):
            raise WebShellControlError("Web Shell pairing result is invalid.")
        _uuid(pairing_launch_id)
        _timestamp(expires_at)
        _trusted_launch_url(trusted_launch.url)
    elif trusted_launch is not None or pairing_launch_id is not None or expires_at is not None:
        raise WebShellControlError("Web Shell control result contains unexpected material.")
    if operation != "origin_rebind" and revoked_binding_count != 0:
        raise WebShellControlError("Web Shell control result contains an invalid count.")


def _require_private_control_path(path: Path) -> None:
    try:
        status = path.lstat()
    except OSError as exc:
        raise WebShellControlUnavailableError(
            "installed Web Shell runtime control is unavailable."
        ) from exc
    if (
        not stat.S_ISSOCK(status.st_mode)
        or stat.S_IMODE(status.st_mode) != 0o600
        or hasattr(os, "getuid")
        and status.st_uid != os.getuid()
    ):
        raise WebShellControlUnavailableError("installed Web Shell runtime control is unavailable.")


def _uuid(value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise WebShellControlError("Web Shell control identity is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise WebShellControlError("Web Shell control identity is invalid.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise WebShellControlError("Web Shell control identity is invalid.")
    return value


def _loopback_origin(value: object) -> str:
    if type(value) is not str or value != value.strip():
        raise WebShellControlError("Web Shell origin is invalid.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise WebShellControlError("Web Shell origin is invalid.") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise WebShellControlError("Web Shell origin is invalid.")
    return f"http://127.0.0.1:{port}"


def _trusted_launch_url(value: object) -> str:
    if type(value) is not str or value != value.strip():
        raise WebShellControlError("trusted Web Shell launch is invalid.")
    try:
        parsed = urlsplit(value)
        _loopback_origin(f"{parsed.scheme}://{parsed.netloc}")
    except (ValueError, WebShellControlError) as exc:
        raise WebShellControlError("trusted Web Shell launch is invalid.") from exc
    parts = parsed.fragment.split("&")
    if (
        parsed.path not in {"", "/"}
        or parsed.query
        or len(parts) != 2
        or not all("=" in part for part in parts)
    ):
        raise WebShellControlError("trusted Web Shell launch is invalid.")
    names = {part.partition("=")[0] for part in parts}
    values = [part.partition("=")[2] for part in parts]
    if (
        names != {"branespace_handoff", "branespace_presenter_handoff"}
        or any(
            len(item) != 43 or any(character not in _URL_SAFE for character in item)
            for item in values
        )
        or values[0] == values[1]
    ):
        raise WebShellControlError("trusted Web Shell launch is invalid.")
    return value


def _timestamp(value: object) -> str:
    if (
        type(value) is not str
        or len(value) != 27
        or value[4] != "-"
        or value[7] != "-"
        or value[10] != "T"
        or value[13] != ":"
        or value[16] != ":"
        or value[19] != "."
        or not value.endswith("Z")
    ):
        raise WebShellControlError("Web Shell control timestamp is invalid.")
    from datetime import datetime

    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise WebShellControlError("Web Shell control timestamp is invalid.") from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ") != value:
        raise WebShellControlError("Web Shell control timestamp is invalid.")
    return value


def _timeout(value: object) -> float:
    if type(value) not in {int, float} or isinstance(value, bool) or not 0 < value <= 30:
        raise WebShellControlError("Web Shell control timeout is invalid.")
    return float(value)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(value: str) -> object:
    raise ValueError(f"unsupported JSON number: {value}")


_URL_SAFE = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


__all__ = (
    "WEB_SHELL_CONTROL_BROWSER_TARGETS",
    "WEB_SHELL_CONTROL_SOCKET_FILENAME",
    "InstalledRuntimeControlListener",
    "WebShellControlError",
    "WebShellControlRequest",
    "WebShellControlResult",
    "WebShellControlUnavailableError",
    "WebShellCoreControlRequest",
    "WebShellCoreControlResult",
    "WebShellUpdateRequest",
    "WebShellUpdateResult",
    "decode_control_request",
    "bind_installed_runtime_control",
    "receive_control_payload",
    "request_installed_runtime_control",
    "send_control_payload",
)
