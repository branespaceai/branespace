from __future__ import annotations

import json
import re
import socket
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

# This module is a private host transport detail. These values are deliberately
# not exported from branespace.app.runtime and are not plugin contract identities.
_COMPUTER_SUPERVISOR_PROTOCOL = "branespace.private.computer_supervisor"
_COMPUTER_SUPERVISOR_HANDSHAKE_FRAME_KIND = "handshake"

_COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES = 4
_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES = 16_384
_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES = 131_072
_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES = 2_228_224
_COMPUTER_SUPERVISOR_ACQUISITION_RESPONSE_MAX_FRAME_BYTES = 22_400_000
_COMPUTER_SUPERVISOR_CONTROL_MAX_FRAME_BYTES = 4_096

# A Windows child starts its isolated interpreter and verifies the staged provider
# before it sends its first frame. One absolute deadline covers launch through ready.
_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS = (
    10_000_000_000 if sys.platform == "win32" else 5_000_000_000
)
_COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS = 152_000_000_000
_COMPUTER_SUPERVISOR_POLL_QUANTUM_NS = 50_000_000
_COMPUTER_SUPERVISOR_WIRE_FAILURE = "computer supervisor wire protocol failure."
_COMPUTER_SUPERVISOR_MAX_INTEGER_TOKEN_CHARACTERS = 20
_COMPUTER_SUPERVISOR_MIN_INTEGER = -(2**63)
_COMPUTER_SUPERVISOR_MAX_INTEGER = (2**63) - 1

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$", re.ASCII)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_FRAME_KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$", re.ASCII)
_HANDSHAKE_BODY_FIELDS = frozenset(
    (
        "supervisor_protocol",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "resource_descriptor_revision",
        "binding_digest",
        "launch_nonce",
        "worker_generation_id",
    )
)
_ENVELOPE_FIELDS = frozenset(("kind", "body"))


class _ComputerSupervisorWireError(RuntimeError):
    """One fixed, non-echoing failure for the private supervisor transport."""

    def __init__(self) -> None:
        super().__init__(_COMPUTER_SUPERVISOR_WIRE_FAILURE)


@final
@dataclass(frozen=True, slots=True, repr=False)
class _ComputerSupervisorHandshakeIdentity:
    """Bounded identity asserted by one exact dedicated supervisor worker."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    resource_descriptor_revision: str
    binding_digest: str
    launch_nonce: str
    worker_generation_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", _require_identifier(self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            _require_identifier(self.provider_plugin_id),
        )
        capability_name = _require_identifier(self.capability_name)
        if capability_name != "computer.execute":
            _fail()
        object.__setattr__(self, "capability_name", capability_name)
        object.__setattr__(
            self,
            "activated_manifest_digest",
            _require_sha256(self.activated_manifest_digest),
        )
        object.__setattr__(
            self,
            "runtime_artifact_revision",
            _require_sha256(self.runtime_artifact_revision),
        )
        object.__setattr__(
            self,
            "contract_steward_plugin_id",
            _require_identifier(self.contract_steward_plugin_id),
        )
        object.__setattr__(self, "contract_id", _require_identifier(self.contract_id))
        object.__setattr__(
            self,
            "contract_digest",
            _require_sha256(self.contract_digest),
        )
        object.__setattr__(
            self,
            "resource_descriptor_revision",
            _require_sha256(self.resource_descriptor_revision),
        )
        object.__setattr__(self, "binding_digest", _require_sha256(self.binding_digest))
        object.__setattr__(
            self,
            "launch_nonce",
            _require_canonical_uuid(self.launch_nonce),
        )
        object.__setattr__(
            self,
            "worker_generation_id",
            _require_canonical_uuid(self.worker_generation_id),
        )

    def __repr__(self) -> str:
        return "<private computer supervisor handshake identity>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer supervisor handshake identities are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer supervisor handshake identities are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer supervisor handshake identities are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer supervisor handshake identities are process-local.")


def _send_computer_supervisor_handshake(
    stream: socket.socket,
    identity: _ComputerSupervisorHandshakeIdentity,
    *,
    deadline_monotonic_ns: int,
) -> None:
    """Send one closed handshake under a short absolute monotonic deadline."""

    if type(identity) is not _ComputerSupervisorHandshakeIdentity:
        _fail()
    _send_envelope(
        stream,
        kind=_COMPUTER_SUPERVISOR_HANDSHAKE_FRAME_KIND,
        body=_handshake_body(identity),
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    )


def _receive_computer_supervisor_handshake(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> _ComputerSupervisorHandshakeIdentity:
    """Receive and validate one exact closed handshake identity."""

    body = _receive_envelope(
        stream,
        expected_kind=_COMPUTER_SUPERVISOR_HANDSHAKE_FRAME_KIND,
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
        cancellation_requested=cancellation_requested,
    )
    return _parse_handshake_body(body)


def _require_expected_computer_supervisor_handshake(
    actual: _ComputerSupervisorHandshakeIdentity,
    expected: _ComputerSupervisorHandshakeIdentity,
) -> None:
    """Fail closed without disclosing which private identity member drifted."""

    exact_actual = _snapshot_handshake_identity(actual)
    exact_expected = _snapshot_handshake_identity(expected)
    if exact_actual != exact_expected:
        _fail()


def _send_envelope(
    stream: socket.socket,
    *,
    kind: str,
    body: Mapping[str, Any],
    maximum_frame_bytes: int,
    deadline_monotonic_ns: int,
    maximum_wait_ns: int = _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    cancellation_requested: Callable[[], bool] | None = None,
) -> None:
    """Encode and send one private, closed two-member canonical JSON envelope.

    Future request, response, shutdown, and error schemas must each validate
    their own closed ``body`` before calling this primitive. This function does
    not allocate any of those private schemas by implication.
    """

    frame_kind = _require_frame_kind(kind)
    frame_body = _snapshot_exact_dict(body)
    maximum = _require_frame_maximum(maximum_frame_bytes)
    encoded: bytes | None = None
    with suppress(Exception):
        encoded = canonical_json_bytes({"body": frame_body, "kind": frame_kind})
    if type(encoded) is not bytes or not encoded or len(encoded) > maximum:
        _fail()
    prefix = len(encoded).to_bytes(_COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES, "big")
    _send_exact(
        stream,
        prefix + encoded,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=maximum_wait_ns,
        cancellation_requested=cancellation_requested,
    )


def _receive_envelope(
    stream: socket.socket,
    *,
    expected_kind: str,
    maximum_frame_bytes: int,
    deadline_monotonic_ns: int,
    maximum_wait_ns: int = _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    cancellation_requested: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Receive one canonical envelope and return its not-yet-semantic body."""

    kind = _require_frame_kind(expected_kind)
    maximum = _require_frame_maximum(maximum_frame_bytes)
    raw_frame = _receive_frame_bytes(
        stream,
        maximum_frame_bytes=maximum,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=maximum_wait_ns,
        cancellation_requested=cancellation_requested,
    )
    envelope = _decode_canonical_object(raw_frame)
    _require_exact_fields(envelope, _ENVELOPE_FIELDS)
    if type(envelope["kind"]) is not str or envelope["kind"] != kind:
        _fail()
    if type(envelope["body"]) is not dict:
        _fail()
    return envelope["body"]


def _receive_frame_bytes(
    stream: socket.socket,
    *,
    maximum_frame_bytes: int,
    deadline_monotonic_ns: int,
    maximum_wait_ns: int = _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    cancellation_requested: Callable[[], bool] | None = None,
) -> bytes:
    maximum = _require_frame_maximum(maximum_frame_bytes)

    def receive() -> bytes:
        prefix = _recv_exact_under_deadline(
            stream,
            _COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES,
            deadline_monotonic_ns=deadline_monotonic_ns,
            cancellation_requested=cancellation_requested,
        )
        frame_length = int.from_bytes(prefix, "big")
        if frame_length < 1 or frame_length > maximum:
            _fail()
        return _recv_exact_under_deadline(
            stream,
            frame_length,
            deadline_monotonic_ns=deadline_monotonic_ns,
            cancellation_requested=cancellation_requested,
        )

    return _with_socket_deadline(
        stream,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=maximum_wait_ns,
        operation=receive,
    )


def _send_exact(
    stream: socket.socket,
    value: bytes,
    *,
    deadline_monotonic_ns: int,
    maximum_wait_ns: int = _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    cancellation_requested: Callable[[], bool] | None = None,
) -> None:
    if type(value) is not bytes or not value:
        _fail()

    def send() -> None:
        view = memoryview(value)
        offset = 0
        while offset < len(view):
            if _is_cancellation_requested(cancellation_requested):
                _fail()
            _set_remaining_timeout(
                stream,
                deadline_monotonic_ns,
                use_poll_quantum=cancellation_requested is not None,
            )
            written: int | None = None
            quantum_elapsed = False
            send_failed = False
            try:
                written = stream.send(view[offset:])
            except TimeoutError:
                quantum_elapsed = True
            except OSError, ValueError:
                send_failed = True
            if quantum_elapsed:
                if (
                    _is_cancellation_requested(cancellation_requested)
                    or time.monotonic_ns() >= deadline_monotonic_ns
                ):
                    _fail()
                continue
            if send_failed:
                _fail()
            if type(written) is not int or written <= 0 or written > len(view) - offset:
                _fail()
            offset += written

    _with_socket_deadline(
        stream,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=maximum_wait_ns,
        operation=send,
    )


def _recv_exact_under_deadline(
    stream: socket.socket,
    byte_count: int,
    *,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> bytes:
    if type(byte_count) is not int or byte_count < 1:
        _fail()
    chunks = bytearray()
    while len(chunks) < byte_count:
        if _is_cancellation_requested(cancellation_requested):
            _fail()
        _set_remaining_timeout(
            stream,
            deadline_monotonic_ns,
            use_poll_quantum=cancellation_requested is not None,
        )
        chunk: bytes | None = None
        quantum_elapsed = False
        receive_failed = False
        try:
            chunk = stream.recv(byte_count - len(chunks))
        except TimeoutError:
            quantum_elapsed = True
        except OSError, ValueError:
            receive_failed = True
        if quantum_elapsed:
            if (
                _is_cancellation_requested(cancellation_requested)
                or time.monotonic_ns() >= deadline_monotonic_ns
            ):
                _fail()
            continue
        if receive_failed:
            _fail()
        if type(chunk) is not bytes or not chunk:
            _fail()
        chunks.extend(chunk)
    return bytes(chunks)


def _with_socket_deadline[T](
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
    maximum_wait_ns: int,
    operation: Callable[[], T],
) -> T:
    if type(stream) is not socket.socket or not callable(operation):
        _fail()
    _require_absolute_deadline(
        deadline_monotonic_ns,
        maximum_wait_ns=maximum_wait_ns,
    )
    previous_timeout: float | None = None
    timeout_read_failed = False
    try:
        previous_timeout = stream.gettimeout()
    except OSError:
        timeout_read_failed = True
    if timeout_read_failed:
        _fail()
    result: T | None = None
    wire_error: _ComputerSupervisorWireError | None = None
    operation_failed = False
    timeout_restore_failed = False
    try:
        _set_remaining_timeout(stream, deadline_monotonic_ns)
        result = operation()
    except _ComputerSupervisorWireError as exc:
        wire_error = exc
    except Exception:
        operation_failed = True
    finally:
        try:
            stream.settimeout(previous_timeout)
        except OSError:
            timeout_restore_failed = True
    if wire_error is not None:
        raise wire_error from None
    if operation_failed or timeout_restore_failed:
        _fail()
    return result  # type: ignore[return-value]


def _set_remaining_timeout(
    stream: socket.socket,
    deadline_monotonic_ns: int,
    *,
    use_poll_quantum: bool = False,
) -> None:
    remaining_ns = deadline_monotonic_ns - time.monotonic_ns()
    if remaining_ns <= 0:
        _fail()
    if use_poll_quantum:
        remaining_ns = min(remaining_ns, _COMPUTER_SUPERVISOR_POLL_QUANTUM_NS)
    timeout_failed = False
    try:
        stream.settimeout(remaining_ns / 1_000_000_000)
    except OSError, OverflowError, ValueError:
        timeout_failed = True
    if timeout_failed:
        _fail()


def _is_cancellation_requested(value: Callable[[], bool] | None) -> bool:
    if value is None:
        return False
    if not callable(value):
        _fail()
    requested: object = None
    probe_failed = False
    try:
        requested = value()
    except BaseException:
        probe_failed = True
    if probe_failed or type(requested) is not bool:
        _fail()
    return requested


def _require_absolute_deadline(value: object, *, maximum_wait_ns: int) -> int:
    if (
        type(value) is not int
        or type(maximum_wait_ns) is not int
        or not 1 <= maximum_wait_ns <= _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS
    ):
        _fail()
    now = time.monotonic_ns()
    if value <= now or value - now > maximum_wait_ns:
        _fail()
    return value


def _decode_canonical_object(value: bytes) -> dict[str, Any]:
    if type(value) is not bytes or not value:
        _fail()
    parsed: Any = None
    decode_failed = False
    try:
        decoded = value.decode("utf-8", errors="strict")
        parsed = json.loads(
            decoded,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_bounded_integer,
            parse_float=_reject_json_number,
            parse_constant=_reject_json_number,
        )
        if type(parsed) is not dict or canonical_json_bytes(parsed) != value:
            decode_failed = True
    except Exception:
        decode_failed = True
    if decode_failed or type(parsed) is not dict:
        _fail()
    return parsed


def _parse_bounded_integer(token: str) -> int:
    if (
        type(token) is not str
        or not token
        or len(token) > _COMPUTER_SUPERVISOR_MAX_INTEGER_TOKEN_CHARACTERS
    ):
        raise ValueError("invalid private wire integer")
    value = int(token)
    if not _COMPUTER_SUPERVISOR_MIN_INTEGER <= value <= _COMPUTER_SUPERVISOR_MAX_INTEGER:
        raise ValueError("invalid private wire integer")
    return value


def _reject_json_number(token: str) -> NoReturn:
    del token
    raise ValueError("unsupported private wire number")


def _handshake_body(identity: _ComputerSupervisorHandshakeIdentity) -> dict[str, str]:
    identity = _snapshot_handshake_identity(identity)
    return {
        "supervisor_protocol": _COMPUTER_SUPERVISOR_PROTOCOL,
        "provider_id": identity.provider_id,
        "provider_plugin_id": identity.provider_plugin_id,
        "capability_name": identity.capability_name,
        "activated_manifest_digest": identity.activated_manifest_digest,
        "runtime_artifact_revision": identity.runtime_artifact_revision,
        "contract_steward_plugin_id": identity.contract_steward_plugin_id,
        "contract_id": identity.contract_id,
        "contract_digest": identity.contract_digest,
        "resource_descriptor_revision": identity.resource_descriptor_revision,
        "binding_digest": identity.binding_digest,
        "launch_nonce": identity.launch_nonce,
        "worker_generation_id": identity.worker_generation_id,
    }


def _snapshot_handshake_identity(
    value: object,
) -> _ComputerSupervisorHandshakeIdentity:
    if type(value) is not _ComputerSupervisorHandshakeIdentity:
        _fail()
    snapshot: _ComputerSupervisorHandshakeIdentity | None = None
    with suppress(Exception):
        snapshot = _ComputerSupervisorHandshakeIdentity(
            provider_id=object.__getattribute__(value, "provider_id"),
            provider_plugin_id=object.__getattribute__(value, "provider_plugin_id"),
            capability_name=object.__getattribute__(value, "capability_name"),
            activated_manifest_digest=object.__getattribute__(
                value,
                "activated_manifest_digest",
            ),
            runtime_artifact_revision=object.__getattribute__(
                value,
                "runtime_artifact_revision",
            ),
            contract_steward_plugin_id=object.__getattribute__(
                value,
                "contract_steward_plugin_id",
            ),
            contract_id=object.__getattribute__(value, "contract_id"),
            contract_digest=object.__getattribute__(value, "contract_digest"),
            resource_descriptor_revision=object.__getattribute__(
                value,
                "resource_descriptor_revision",
            ),
            binding_digest=object.__getattribute__(value, "binding_digest"),
            launch_nonce=object.__getattribute__(value, "launch_nonce"),
            worker_generation_id=object.__getattribute__(value, "worker_generation_id"),
        )
    if snapshot is None or snapshot != value:
        _fail()
    return snapshot


def _parse_handshake_body(value: object) -> _ComputerSupervisorHandshakeIdentity:
    if type(value) is not dict:
        _fail()
    _require_exact_fields(value, _HANDSHAKE_BODY_FIELDS)
    if value["supervisor_protocol"] != _COMPUTER_SUPERVISOR_PROTOCOL:
        _fail()
    parsed: _ComputerSupervisorHandshakeIdentity | None = None
    with suppress(Exception):
        parsed = _ComputerSupervisorHandshakeIdentity(
            provider_id=value["provider_id"],
            provider_plugin_id=value["provider_plugin_id"],
            capability_name=value["capability_name"],
            activated_manifest_digest=value["activated_manifest_digest"],
            runtime_artifact_revision=value["runtime_artifact_revision"],
            contract_steward_plugin_id=value["contract_steward_plugin_id"],
            contract_id=value["contract_id"],
            contract_digest=value["contract_digest"],
            resource_descriptor_revision=value["resource_descriptor_revision"],
            binding_digest=value["binding_digest"],
            launch_nonce=value["launch_nonce"],
            worker_generation_id=value["worker_generation_id"],
        )
    if parsed is None:
        _fail()
    return parsed


def _require_exact_fields(value: dict[str, Any], expected: frozenset[str]) -> None:
    if (
        type(value) is not dict
        or len(value) != len(expected)
        or any(type(key) is not str or key not in expected for key in value)
    ):
        _fail()


def _snapshot_exact_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        _fail()
    return dict(value)


def _require_frame_kind(value: object) -> str:
    if type(value) is not str or _FRAME_KIND_PATTERN.fullmatch(value) is None:
        _fail()
    return value


def _require_frame_maximum(value: object) -> int:
    if (
        type(value) is not int
        or value < 1
        or value > _COMPUTER_SUPERVISOR_ACQUISITION_RESPONSE_MAX_FRAME_BYTES
    ):
        _fail()
    return value


def _require_identifier(value: object) -> str:
    if type(value) is not str or not value:
        _fail()
    utf8_length: int | None = None
    with suppress(UnicodeEncodeError):
        utf8_length = len(value.encode("utf-8", errors="strict"))
    if utf8_length is None or utf8_length > 255 or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        _fail()
    return value


def _require_sha256(value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        _fail()
    return value


def _require_canonical_uuid(value: object) -> str:
    if type(value) is not str:
        _fail()
    parsed: UUID | None = None
    with suppress(ValueError, AttributeError):
        parsed = UUID(value)
    if parsed is None or parsed.variant != RFC_4122 or str(parsed) != value:
        _fail()
    return value


def _fail() -> NoReturn:
    raise _ComputerSupervisorWireError from None
