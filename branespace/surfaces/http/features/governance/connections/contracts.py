from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol


class ConnectionCommandRejected(ValueError):
    """Raised when a connection command is rejected before mutation."""


class ConnectionReaderUnavailable(RuntimeError):
    """Raised when the bounded connection projection cannot be read safely."""


@dataclass(frozen=True)
class ConnectionRecordProjection:
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: str
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None
    deleted_at: str | None


@dataclass(frozen=True)
class ConnectionDefaultProjection:
    connection_type_id: str
    connection_id: str | None
    available: bool
    reason: str | None


@dataclass(frozen=True)
class ConnectionListProjection:
    schema_version: Literal[1]
    returned_count: int
    default_count: int
    connections: tuple[ConnectionRecordProjection, ...]
    defaults: tuple[ConnectionDefaultProjection, ...]


@dataclass(frozen=True)
class ConnectionCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    event_type: str | None
    already_disabled: bool | None
    already_deleted: bool | None
    connection: ConnectionRecordProjection | None


@dataclass(frozen=True)
class ConnectionDefaultCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection_type_id: str | None
    connection_id: str | None
    set_at: str | None


class ConnectionCommand(Protocol):
    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        display_name: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionCommandProjection: ...

    def update(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_id: str,
        display_name: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
        definition_review: Mapping[str, str] | None = None,
    ) -> ConnectionCommandProjection: ...

    def disable(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_id: str,
    ) -> ConnectionCommandProjection: ...

    def delete(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_id: str,
    ) -> ConnectionCommandProjection: ...

    def set_global_default(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        connection_id: str,
    ) -> ConnectionDefaultCommandProjection: ...


class ConnectionReader(Protocol):
    def list_connections(self) -> ConnectionListProjection: ...
