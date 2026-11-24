from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    validate_secret_ref_map,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.transactions import TransactionError

from .contract_resolution import (
    ConnectionContractResolutionError,
    ConnectionContractResolutionUnavailable,
    ResolvedConnectionType,
    resolve_activated_connection_type_in_session,
    validate_connection_settings_against_schema,
)
from .dtos import (
    ConnectionDefaultResolutionResult,
    ConnectionDefinitionReview,
    ConnectionInspectResult,
    ConnectionListResult,
    ConnectionRecordResult,
)
from .storage import connection_storage


class ConnectionQueryError(RuntimeError):
    """Raised when connection records cannot be inspected."""


CONNECTION_QUERY_OPERATION_ERRORS = (
    ConnectionValidationError,
    CoreStorageUnavailable,
    ConversationStorageError,
    TransactionError,
)


def list_connections(
    *, home: Path | None, storage_provider: ConversationStorageProvider
) -> ConnectionListResult:
    app_home = resolve_home(home)
    try:
        provider = connection_storage(storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            records = session.connections.list_records()
    except CONNECTION_QUERY_OPERATION_ERRORS:
        raise ConnectionQueryError("selected connection storage is unavailable.") from None
    return ConnectionListResult(
        app_home=app_home,
        connections=tuple(connection_record_result(record) for record in records),
    )


def get_connection(
    *, home: Path | None, connection_id: str, storage_provider: ConversationStorageProvider
) -> ConnectionInspectResult:
    app_home = resolve_home(home)
    try:
        provider = connection_storage(storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            record = session.connections.get(connection_id)
    except CONNECTION_QUERY_OPERATION_ERRORS:
        raise ConnectionQueryError("selected connection storage is unavailable.") from None
    if record is None:
        raise ConnectionQueryError(f"connection not found: {connection_id}.")
    return ConnectionInspectResult(app_home=app_home, connection=connection_record_result(record))


def resolve_global_default_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    storage_provider: ConversationStorageProvider,
    _resolved_connection_type: ResolvedConnectionType | None = None,
    _source_discovery=None,
    _activation_candidates=None,
) -> ConnectionDefaultResolutionResult:
    """Read a default using a snapshot from the required storage provider."""
    try:
        provider = connection_storage(storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            return resolve_global_default_connection_in_session(
                home=home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                storage_session=session,
                _resolved_connection_type=_resolved_connection_type,
                _source_discovery=_source_discovery,
                _activation_candidates=_activation_candidates,
            )
    except CONNECTION_QUERY_OPERATION_ERRORS:
        raise ConnectionQueryError("selected connection contracts are unavailable.") from None


def resolve_global_default_connection_in_session(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    storage_session: ConversationStorageSession,
    _resolved_connection_type: ResolvedConnectionType | None = None,
    _source_discovery=None,
    _activation_candidates=None,
) -> ConnectionDefaultResolutionResult:
    """Join the caller's snapshot or writer without choosing or opening storage."""
    if storage_session is None:
        raise TypeError("connection default reads require a storage session.")
    # Only an app-owned type resolved immediately before this callback-free
    # read may be shared. Standalone callers still resolve the type freshly.
    if _resolved_connection_type is not None and (
        type(_resolved_connection_type) is not ResolvedConnectionType
        or _resolved_connection_type.connection_type_id != connection_type_id
    ):
        raise ConnectionQueryError("activated connection contracts are unavailable.")
    app_home = resolve_home(home)
    session = storage_session
    try:
        store = session.connections
        default = store.get_global_default(connection_type_id)
        if default is None:
            return unavailable_default_result(
                app_home=app_home,
                connection_type_id=connection_type_id,
                default_connection_id=None,
                reason="no default connection",
            )
        record = store.get(default.connection_id)
        resolved = resolve_activated_connection_type_in_session(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=default.connection_type_id,
            storage_session=session,
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        )
        if _resolved_connection_type is not None and _resolved_connection_type != resolved:
            raise ConnectionContractResolutionUnavailable("activated connection type changed.")
    except (*CONNECTION_QUERY_OPERATION_ERRORS, ConnectionContractResolutionUnavailable):
        raise ConnectionQueryError("selected connection contracts are unavailable.") from None
    except ConnectionContractResolutionError as exc:
        return unavailable_default_result(
            app_home=app_home,
            connection_type_id=connection_type_id,
            default_connection_id=default.connection_id,
            reason=str(exc),
        )

    return project_global_default_connection(
        app_home=app_home,
        default=default,
        record=record,
        resolved=resolved,
    )


def project_global_default_connection(
    *,
    app_home: Path,
    default: ConnectionDefaultRecord,
    record: ConnectionRecord | None,
    resolved: ResolvedConnectionType,
) -> ConnectionDefaultResolutionResult:
    """Validate a supplied default and exact activated contract without storage."""
    connection_type_id = default.connection_type_id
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
        if (
            record.connection_id != default.connection_id
            or record.connection_type_id != connection_type_id
        ):
            raise ConnectionContractResolutionError("default connection selection mismatch.")
        if record.declaring_plugin_id != resolved.plugin_id:
            raise ConnectionContractResolutionError("default connection declaring plugin mismatch.")
        if record.connection_type_digest != resolved.digest:
            return ConnectionDefaultResolutionResult(
                app_home=app_home,
                connection_type_id=connection_type_id,
                default_connection_id=default.connection_id,
                available=False,
                reason="default connection digest mismatch.",
                connection=None,
                definition_review=ConnectionDefinitionReview(
                    connection_id=record.connection_id,
                    connection_type_id=connection_type_id,
                    declaring_plugin_id=resolved.plugin_id,
                    display_name=record.display_name,
                ),
            )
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
