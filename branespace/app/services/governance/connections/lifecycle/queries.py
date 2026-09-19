from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.connections.store import (
    ConnectionReadError,
    SQLiteConnectionStore,
    read_connection_records,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    validate_secret_ref_map,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .contract_resolution import (
    ConnectionContractResolutionError,
    ConnectionContractResolutionUnavailable,
    ResolvedConnectionType,
    resolve_activated_connection_type,
    validate_connection_settings_against_schema,
)
from .dtos import (
    ConnectionDefaultResolutionResult,
    ConnectionInspectResult,
    ConnectionListResult,
    ConnectionRecordResult,
)


class ConnectionQueryError(RuntimeError):
    """Raised when connection records cannot be inspected."""


CONNECTION_QUERY_OPERATION_ERRORS = (
    ConnectionValidationError,
    *DATABASE_OPERATION_ERRORS,
)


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


def resolve_global_default_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    _resolved_connection_type: ResolvedConnectionType | None = None,
) -> ConnectionDefaultResolutionResult:
    # Only an app-owned type resolved immediately before this callback-free
    # read may be shared. Standalone callers still resolve the type freshly.
    if _resolved_connection_type is not None and (
        type(_resolved_connection_type) is not ResolvedConnectionType
        or _resolved_connection_type.connection_type_id != connection_type_id
    ):
        raise ConnectionQueryError("activated connection contracts are unavailable.")
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return unavailable_default_result(
            app_home=app_home,
            connection_type_id=connection_type_id,
            default_connection_id=None,
            reason="no default connection",
        )

    try:
        with closing(connect_readonly_database(db_path)) as connection:
            store = SQLiteConnectionStore(connection)
            default = store.get_global_default(connection_type_id)
            if default is None:
                return unavailable_default_result(
                    app_home=app_home,
                    connection_type_id=connection_type_id,
                    default_connection_id=None,
                    reason="no default connection",
                )
            record = store.get(default.connection_id)
    except CONNECTION_QUERY_OPERATION_ERRORS as exc:
        raise ConnectionQueryError(str(exc)) from exc

    if record is None:
        return unavailable_default_result(
            app_home=app_home,
            connection_type_id=connection_type_id,
            default_connection_id=default.connection_id,
            reason="default connection is missing",
        )
    if record.status is not ConnectionStatus.ACTIVE:
        return unavailable_default_result(
            app_home=app_home,
            connection_type_id=default.connection_type_id,
            default_connection_id=default.connection_id,
            reason="default connection is unavailable",
        )

    try:
        resolved = _resolved_connection_type
        if resolved is None:
            resolved = resolve_activated_connection_type(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=default.connection_type_id,
            )
        elif resolved.connection_type_id != default.connection_type_id:
            raise ConnectionContractResolutionError("default connection type mismatch.")
        if record.declaring_plugin_id != resolved.plugin_id:
            raise ConnectionContractResolutionError("default connection declaring plugin mismatch.")
        if record.connection_type_digest != resolved.digest:
            raise ConnectionContractResolutionError("default connection digest mismatch.")
        validate_connection_settings_against_schema(record.settings, resolved.settings_schema)
        validate_secret_ref_map(
            record.secret_refs,
            required_names=resolved.required_secret_names,
            allowed_names=resolved.allowed_secret_names,
        )
    except ConnectionContractResolutionUnavailable:
        raise ConnectionQueryError("activated connection contracts are unavailable.") from None
    except (ConnectionContractResolutionError, ConnectionValidationError) as exc:
        return unavailable_default_result(
            app_home=app_home,
            connection_type_id=default.connection_type_id,
            default_connection_id=default.connection_id,
            reason=str(exc),
        )

    return ConnectionDefaultResolutionResult(
        app_home=app_home,
        connection_type_id=default.connection_type_id,
        default_connection_id=default.connection_id,
        available=True,
        reason=None,
        connection=connection_record_result(record),
    )


def unavailable_default_result(
    *,
    app_home: Path,
    connection_type_id: str,
    default_connection_id: str | None,
    reason: str,
) -> ConnectionDefaultResolutionResult:
    return ConnectionDefaultResolutionResult(
        app_home=app_home,
        connection_type_id=connection_type_id,
        default_connection_id=default_connection_id,
        available=False,
        reason=reason,
        connection=None,
    )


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
