from __future__ import annotations

import math
from enum import StrEnum
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID

__all__ = (
    "ExecuteSupervisedComputerCommand",
    "PrepareSupervisedComputerCommand",
    "PrepareSupervisedComputerCommandResult",
    "PrepareSupervisedComputerCommandState",
)

_INVALID_COMMAND_REASON = "computer execution command input is invalid."
_INVALID_PREPARE_RESULT_REASON = "computer execution preparation result is invalid."
_SNAPSHOT_UNAVAILABLE = object()
_MAX_OPAQUE_SNAPSHOT_DEPTH = 128
_MAX_AUTHORITY_SCOPE_UTF8_BYTES = 8_192
_MAX_IDEMPOTENCY_KEY_UTF8_BYTES = 128
_LOCAL_CLI_COMMAND_ORIGIN = "local.cli"
_LOCAL_HTTP_COMMAND_ORIGIN = "local.http"
_PREPARE_REQUEST_SCHEMA_ID = "computer.execute.prepare_request.direct_supervised.v1"
_MAX_PREPARE_REQUEST_CANONICAL_BYTES = 131_072
_PREPARE_REQUEST_FIELDS = frozenset({"schema_id", "resource_reference", "request"})
_SIGNED_64_MIN = -(2**63)
_SIGNED_64_MAX = (2**63) - 1


class PrepareSupervisedComputerCommandState(StrEnum):
    PREPARED = "prepared"
    COMMAND_DENIED = "command_denied"
    UNAVAILABLE = "unavailable"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"


@final
class PrepareSupervisedComputerCommand:
    """One transient, transport-neutral challenge-preparation command.

    The selected resource contract validates the nested request later. This
    DTO admits only the closed prepare-request envelope and takes one bounded
    snapshot of exact built-in canonical-JSON values without invoking
    caller-defined protocols.
    """

    __slots__ = (
        "_authority_scope",
        "_command_origin",
        "_prepare_request_payload",
    )

    def __init__(
        self,
        *,
        prepare_request_payload: object,
        command_origin: str,
        authority_scope: str,
    ) -> None:
        exact_origin = _command_origin(command_origin)
        exact_scope = _authority_scope(authority_scope)
        request_snapshot = _try_snapshot_prepare_request(prepare_request_payload)
        if request_snapshot is _SNAPSHOT_UNAVAILABLE:
            raise ValueError(_INVALID_COMMAND_REASON)

        object.__setattr__(self, "_prepare_request_payload", request_snapshot)
        object.__setattr__(self, "_command_origin", exact_origin)
        object.__setattr__(self, "_authority_scope", exact_scope)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("PrepareSupervisedComputerCommand cannot be subclassed.")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError("PrepareSupervisedComputerCommand is immutable.")

    @property
    def prepare_request_payload(self) -> object:
        snapshot = _try_snapshot_transport_tree(self._prepare_request_payload)
        if snapshot is _SNAPSHOT_UNAVAILABLE:
            raise RuntimeError(_INVALID_COMMAND_REASON)
        return snapshot

    @property
    def command_origin(self) -> str:
        return self._command_origin

    @property
    def authority_scope(self) -> str:
        return self._authority_scope

    def __repr__(self) -> str:
        return "<PrepareSupervisedComputerCommand redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommand cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("PrepareSupervisedComputerCommand cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommand cannot be serialized.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("PrepareSupervisedComputerCommand cannot be serialized.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommand cannot be serialized.")


@final
class PrepareSupervisedComputerCommandResult:
    """One process-local, representation-redacted preparation result.

    The application-service factory owns exact domain-result type admission.
    This neutral capsule enforces only the closed state/presence shape.
    """

    __slots__ = ("_prepare_result", "_state")

    def __init__(
        self,
        *,
        state: PrepareSupervisedComputerCommandState,
        prepare_result: object | None,
    ) -> None:
        if type(state) is not PrepareSupervisedComputerCommandState:
            raise ValueError(_INVALID_PREPARE_RESULT_REASON)
        if (state is PrepareSupervisedComputerCommandState.PREPARED) != (
            prepare_result is not None
        ):
            raise ValueError(_INVALID_PREPARE_RESULT_REASON)

        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "_prepare_result", prepare_result)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be subclassed.")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError("PrepareSupervisedComputerCommandResult is immutable.")

    @property
    def state(self) -> PrepareSupervisedComputerCommandState:
        return self._state

    @property
    def prepare_result(self) -> object | None:
        return self._prepare_result

    def __repr__(self) -> str:
        return "<PrepareSupervisedComputerCommandResult redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be serialized.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be serialized.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("PrepareSupervisedComputerCommandResult cannot be serialized.")


@final
class ExecuteSupervisedComputerCommand:
    """One transient, transport-neutral supervised-execution command.

    ``packet_payload`` is deliberately opaque here. Exact built-in JSON trees
    are snapshotted without invoking caller-defined protocols. Unsupported,
    cyclic, over-depth, or non-finite input fails closed before service use.
    """

    __slots__ = (
        "_authority_scope",
        "_command_origin",
        "_idempotency_key",
        "_packet_payload",
    )

    def __init__(
        self,
        *,
        packet_payload: object,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str | None,
    ) -> None:
        exact_origin = _command_origin(command_origin)
        exact_scope = _authority_scope(authority_scope)
        exact_idempotency_key = _idempotency_key(
            command_origin=exact_origin,
            value=idempotency_key,
        )
        packet_snapshot = _try_snapshot_transport_tree(packet_payload)
        if packet_snapshot is _SNAPSHOT_UNAVAILABLE:
            raise ValueError(_INVALID_COMMAND_REASON)

        object.__setattr__(self, "_packet_payload", packet_snapshot)
        object.__setattr__(self, "_command_origin", exact_origin)
        object.__setattr__(self, "_authority_scope", exact_scope)
        object.__setattr__(self, "_idempotency_key", exact_idempotency_key)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        del cls, kwargs
        raise TypeError("ExecuteSupervisedComputerCommand cannot be subclassed.")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        del name, value
        raise AttributeError("ExecuteSupervisedComputerCommand is immutable.")

    @property
    def packet_payload(self) -> object:
        snapshot = _try_snapshot_transport_tree(self._packet_payload)
        if snapshot is _SNAPSHOT_UNAVAILABLE:
            raise RuntimeError(_INVALID_COMMAND_REASON)
        return snapshot

    @property
    def command_origin(self) -> str:
        return self._command_origin

    @property
    def authority_scope(self) -> str:
        return self._authority_scope

    @property
    def idempotency_key(self) -> str | None:
        return self._idempotency_key

    def __repr__(self) -> str:
        return "<ExecuteSupervisedComputerCommand redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("ExecuteSupervisedComputerCommand cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("ExecuteSupervisedComputerCommand cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("ExecuteSupervisedComputerCommand cannot be serialized.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("ExecuteSupervisedComputerCommand cannot be serialized.")

    def __getstate__(self) -> NoReturn:
        raise TypeError("ExecuteSupervisedComputerCommand cannot be serialized.")


def _command_origin(value: object) -> str:
    if type(value) is not str or value not in (
        _LOCAL_CLI_COMMAND_ORIGIN,
        _LOCAL_HTTP_COMMAND_ORIGIN,
    ):
        raise ValueError(_INVALID_COMMAND_REASON)
    return value


def _authority_scope(value: object) -> str:
    if type(value) is not str:
        raise ValueError(_INVALID_COMMAND_REASON)
    utf8_bytes = 0
    for character in value:
        code_point = ord(character)
        if character == "\x00" or 0xD800 <= code_point <= 0xDFFF:
            raise ValueError(_INVALID_COMMAND_REASON)
        utf8_bytes += _unicode_scalar_utf8_width(code_point)
        if utf8_bytes > _MAX_AUTHORITY_SCOPE_UTF8_BYTES:
            raise ValueError(_INVALID_COMMAND_REASON)
    if not value or value != value.strip():
        raise ValueError(_INVALID_COMMAND_REASON)
    return value


def _idempotency_key(
    *,
    command_origin: str,
    value: object,
) -> str | None:
    if command_origin == _LOCAL_CLI_COMMAND_ORIGIN:
        if value is not None:
            raise ValueError(_INVALID_COMMAND_REASON)
        return None
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(_INVALID_COMMAND_REASON)
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(_INVALID_COMMAND_REASON) from None
    if len(encoded) > _MAX_IDEMPOTENCY_KEY_UTF8_BYTES:
        raise ValueError(_INVALID_COMMAND_REASON)
    return value


def _try_snapshot_prepare_request(value: object) -> object:
    try:
        if (
            type(value) is not dict
            or dict.__len__(value) != len(_PREPARE_REQUEST_FIELDS)
            or frozenset(dict.keys(value)) != _PREPARE_REQUEST_FIELDS
        ):
            return _SNAPSHOT_UNAVAILABLE
        if (
            dict.__getitem__(value, "schema_id") != _PREPARE_REQUEST_SCHEMA_ID
            or type(dict.__getitem__(value, "schema_id")) is not str
        ):
            return _SNAPSHOT_UNAVAILABLE
        _canonical_resource_reference(dict.__getitem__(value, "resource_reference"))
        if type(dict.__getitem__(value, "request")) is not dict:
            return _SNAPSHOT_UNAVAILABLE

        budget = _CanonicalSnapshotBudget(maximum=_MAX_PREPARE_REQUEST_CANONICAL_BYTES)
        snapshot = _snapshot_bounded_canonical_transport_tree(
            value,
            depth=0,
            active_container_ids=set(),
            budget=budget,
        )
        if (
            type(snapshot) is not dict
            or dict.__len__(snapshot) != len(_PREPARE_REQUEST_FIELDS)
            or frozenset(dict.keys(snapshot)) != _PREPARE_REQUEST_FIELDS
            or type(snapshot["schema_id"]) is not str
            or snapshot["schema_id"] != _PREPARE_REQUEST_SCHEMA_ID
            or type(snapshot["request"]) is not dict
        ):
            return _SNAPSHOT_UNAVAILABLE
        _canonical_resource_reference(snapshot["resource_reference"])
        return snapshot
    except Exception:
        return _SNAPSHOT_UNAVAILABLE


def _canonical_resource_reference(value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ValueError(_INVALID_COMMAND_REASON)
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        raise ValueError(_INVALID_COMMAND_REASON) from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(_INVALID_COMMAND_REASON)
    return value


class _CanonicalSnapshotBudget:
    __slots__ = ("_maximum", "_used")

    def __init__(self, *, maximum: int) -> None:
        self._maximum = maximum
        self._used = 0

    def consume(self, amount: int) -> None:
        self._used += amount
        if self._used > self._maximum:
            raise ValueError(_INVALID_COMMAND_REASON)


def _snapshot_bounded_canonical_transport_tree(
    value: object,
    *,
    depth: int,
    active_container_ids: set[int],
    budget: _CanonicalSnapshotBudget,
) -> object:
    """Snapshot while counting exact branespace.canonical_json.v1 bytes."""

    value_type = type(value)
    if value is None:
        budget.consume(4)
        return None
    if value_type is bool:
        budget.consume(4 if value else 5)
        return value
    if value_type is int:
        if value < _SIGNED_64_MIN or value > _SIGNED_64_MAX:
            return _SNAPSHOT_UNAVAILABLE
        budget.consume(len(str(value)))
        return value
    if value_type is str:
        _consume_canonical_string(value, budget=budget)
        return value
    if value_type is float:
        return _SNAPSHOT_UNAVAILABLE
    if depth >= _MAX_OPAQUE_SNAPSHOT_DEPTH:
        return _SNAPSHOT_UNAVAILABLE
    if value_type is dict:
        container_id = id(value)
        if container_id in active_container_ids:
            return _SNAPSHOT_UNAVAILABLE
        active_container_ids.add(container_id)
        budget.consume(2)
        try:
            snapshot: dict[str, object] = {}
            for index, (key, nested) in enumerate(dict.items(value)):
                if type(key) is not str:
                    return _SNAPSHOT_UNAVAILABLE
                if index:
                    budget.consume(1)
                _consume_canonical_string(key, budget=budget)
                budget.consume(1)
                nested_snapshot = _snapshot_bounded_canonical_transport_tree(
                    nested,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                    budget=budget,
                )
                if nested_snapshot is _SNAPSHOT_UNAVAILABLE:
                    return _SNAPSHOT_UNAVAILABLE
                snapshot[key] = nested_snapshot
            return snapshot
        finally:
            active_container_ids.remove(container_id)
    if value_type is list:
        container_id = id(value)
        if container_id in active_container_ids:
            return _SNAPSHOT_UNAVAILABLE
        active_container_ids.add(container_id)
        budget.consume(2)
        try:
            snapshot_items: list[object] = []
            for index, nested in enumerate(list.__iter__(value)):
                if index:
                    budget.consume(1)
                nested_snapshot = _snapshot_bounded_canonical_transport_tree(
                    nested,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                    budget=budget,
                )
                if nested_snapshot is _SNAPSHOT_UNAVAILABLE:
                    return _SNAPSHOT_UNAVAILABLE
                snapshot_items.append(nested_snapshot)
            return snapshot_items
        finally:
            active_container_ids.remove(container_id)
    return _SNAPSHOT_UNAVAILABLE


def _consume_canonical_string(
    value: str,
    *,
    budget: _CanonicalSnapshotBudget,
) -> None:
    budget.consume(2)
    for character in value:
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise ValueError(_INVALID_COMMAND_REASON)
        if character in {'"', "\\"}:
            budget.consume(2)
        elif code_point <= 0x1F:
            budget.consume(6)
        else:
            budget.consume(_unicode_scalar_utf8_width(code_point))


def _unicode_scalar_utf8_width(code_point: int) -> int:
    if code_point <= 0x7F:
        return 1
    if code_point <= 0x7FF:
        return 2
    if code_point <= 0xFFFF:
        return 3
    return 4


def _try_snapshot_transport_tree(value: object) -> object:
    try:
        return _snapshot_transport_tree(
            value,
            depth=0,
            active_container_ids=set(),
        )
    except Exception:
        return _SNAPSHOT_UNAVAILABLE


def _snapshot_transport_tree(
    value: object,
    *,
    depth: int,
    active_container_ids: set[int],
) -> object:
    value_type = type(value)
    if value is None or value_type in (bool, int, str):
        return value
    if value_type is float:
        return value if math.isfinite(value) else _SNAPSHOT_UNAVAILABLE
    if depth >= _MAX_OPAQUE_SNAPSHOT_DEPTH:
        return _SNAPSHOT_UNAVAILABLE
    if value_type is dict:
        container_id = id(value)
        if container_id in active_container_ids:
            return _SNAPSHOT_UNAVAILABLE
        active_container_ids.add(container_id)
        try:
            snapshot: dict[str, object] = {}
            for key, nested in dict.items(value):
                if type(key) is not str:
                    return _SNAPSHOT_UNAVAILABLE
                nested_snapshot = _snapshot_transport_tree(
                    nested,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                )
                if nested_snapshot is _SNAPSHOT_UNAVAILABLE:
                    return _SNAPSHOT_UNAVAILABLE
                snapshot[key] = nested_snapshot
            return snapshot
        finally:
            active_container_ids.remove(container_id)
    if value_type is list:
        container_id = id(value)
        if container_id in active_container_ids:
            return _SNAPSHOT_UNAVAILABLE
        active_container_ids.add(container_id)
        try:
            snapshot_items: list[object] = []
            for nested in list.__iter__(value):
                nested_snapshot = _snapshot_transport_tree(
                    nested,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                )
                if nested_snapshot is _SNAPSHOT_UNAVAILABLE:
                    return _SNAPSHOT_UNAVAILABLE
                snapshot_items.append(nested_snapshot)
            return snapshot_items
        finally:
            active_container_ids.remove(container_id)
    return _SNAPSHOT_UNAVAILABLE
