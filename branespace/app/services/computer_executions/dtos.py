from __future__ import annotations

import math
from typing import Any, NoReturn, final

__all__ = ("ExecuteSupervisedComputerCommand",)

_INVALID_COMMAND_REASON = "computer execution command input is invalid."
_SNAPSHOT_UNAVAILABLE = object()
_MAX_OPAQUE_SNAPSHOT_DEPTH = 128
_MAX_AUTHORITY_SCOPE_UTF8_BYTES = 8_192
_MAX_IDEMPOTENCY_KEY_UTF8_BYTES = 128
_LOCAL_CLI_COMMAND_ORIGIN = "local.cli"
_LOCAL_HTTP_COMMAND_ORIGIN = "local.http"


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
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(_INVALID_COMMAND_REASON) from None
    if (
        not value
        or value != value.strip()
        or "\x00" in value
        or len(encoded) > _MAX_AUTHORITY_SCOPE_UTF8_BYTES
    ):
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
