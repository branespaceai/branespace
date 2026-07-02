from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.connections.store import (
    ConnectionReadError,
    read_connection_records,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.connections import ConnectionRecord, ConnectionStatus
from branespace.kernel.domain.json_values import to_json_compatible

from .dtos import (
    ConnectionInspectResult,
    ConnectionListResult,
    ConnectionRecordResult,
)


class ConnectionQueryError(RuntimeError):
    """Raised when connection records cannot be inspected."""


def list_connections(*, home: Path | None) -> ConnectionListResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ConnectionListResult(app_home=app_home, connections=())
    try:
        records = read_connection_records(db_path)
    except ConnectionReadError as exc:
        raise ConnectionQueryError(str(exc)) from exc
    return ConnectionListResult(
        app_home=app_home,
        connections=tuple(connection_record_result(record) for record in records),
    )


def get_connection(*, home: Path | None, connection_id: str) -> ConnectionInspectResult:
    result = list_connections(home=home)
    for record in result.connections:
        if record.connection_id == connection_id:
            return ConnectionInspectResult(app_home=result.app_home, connection=record)
    raise ConnectionQueryError(f"connection not found: {connection_id}.")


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
