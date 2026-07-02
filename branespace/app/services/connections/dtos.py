from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
    ConnectionStatus,
)
from branespace.kernel.domain.json_values import to_json_compatible


@dataclass(frozen=True)
class ConnectionRecordResult:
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
class ConnectionCommandResult(ConnectionRecordResult):
    event_type: str | None
    already_disabled: bool
    already_deleted: bool


@dataclass(frozen=True)
class ConnectionListResult:
    app_home: Path
    connections: tuple[ConnectionRecordResult, ...]


@dataclass(frozen=True)
class ConnectionInspectResult:
    app_home: Path
    connection: ConnectionRecordResult


@dataclass(frozen=True)
class ConnectionDefaultResult:
    connection_type_id: str
    connection_id: str
    set_at: str


def connection_record_result(record: ConnectionRecord) -> ConnectionRecordResult:
    return ConnectionRecordResult(
        connection_id=record.connection_id,
        display_name=record.display_name,
        connection_type_id=record.connection_type_id,
        declaring_plugin_id=record.declaring_plugin_id,
        connection_type_digest=record.connection_type_digest,
        status=connection_status_value(record.status),
        settings=json_object_result(record.settings),
        secret_refs=string_mapping_result(record.secret_refs),
        created_at=record.created_at,
        updated_at=record.updated_at,
        disabled_at=record.disabled_at,
        deleted_at=record.deleted_at,
    )


def connection_command_result(
    record: ConnectionRecord,
    *,
    event_type: str | None,
    already_disabled: bool = False,
    already_deleted: bool = False,
) -> ConnectionCommandResult:
    result = connection_record_result(record)
    return ConnectionCommandResult(
        connection_id=result.connection_id,
        display_name=result.display_name,
        connection_type_id=result.connection_type_id,
        declaring_plugin_id=result.declaring_plugin_id,
        connection_type_digest=result.connection_type_digest,
        status=result.status,
        settings=result.settings,
        secret_refs=result.secret_refs,
        created_at=result.created_at,
        updated_at=result.updated_at,
        disabled_at=result.disabled_at,
        deleted_at=result.deleted_at,
        event_type=event_type,
        already_disabled=already_disabled,
        already_deleted=already_deleted,
    )


def connection_default_result(record: ConnectionDefaultRecord) -> ConnectionDefaultResult:
    return ConnectionDefaultResult(
        connection_type_id=record.connection_type_id,
        connection_id=record.connection_id,
        set_at=record.set_at,
    )


def connection_status_value(status: ConnectionStatus | str) -> str:
    if isinstance(status, ConnectionStatus):
        return status.value
    return str(status)


def json_object_result(value: Mapping[str, Any]) -> Mapping[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, dict):
        return MappingProxyType({})
    return MappingProxyType(compatible)


def string_mapping_result(value: Mapping[str, str]) -> Mapping[str, str]:
    return MappingProxyType({key: str(nested_value) for key, nested_value in value.items()})
