from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.connections import (
    CONNECTION_DEFAULT_SET_COMMAND,
    ConnectionCommandError,
    ConnectionCommandResult,
    ConnectionDefaultResolutionResult,
    ConnectionDefaultResult,
    ConnectionQueryError,
    ConnectionRecordResult,
    list_connections,
    resolve_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.app.services.governance.local_access.http_connections import (
    LocalHttpConnectionCommandResult,
    create_connection_from_local_http,
    delete_connection_from_local_http,
    disable_connection_from_local_http,
    set_global_default_connection_from_local_http,
    update_connection_from_local_http,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.governance.connections.contracts import (
    ConnectionCommandProjection,
    ConnectionCommandRejected,
    ConnectionDefaultCommandProjection,
    ConnectionDefaultProjection,
    ConnectionListProjection,
    ConnectionReaderUnavailable,
    ConnectionRecordProjection,
)

MAX_CONNECTION_PROJECTION_RECORDS = 500


def _resolve_mounted_global_default_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    mounted_runtime,
    storage_provider: ConversationStorageProvider,
) -> ConnectionDefaultResolutionResult:
    """Compose runtime currentness with the inert default-connection query."""
    app_home = resolve_home(home)
    roots = tuple(Path(root) for root in plugin_source_roots)

    def inspect():
        runtime = mounted_runtime.loading_result_for_host(app_home=app_home, source_roots=roots)
        with _borrow_published_runtime_sources(
            home=app_home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
        ) as published:
            resolved = None
            if published is not None:
                resolved = resolve_activated_connection_type(
                    app_home,
                    roots,
                    connection_type_id,
                    storage_provider=storage_provider,
                    _source_discovery=published[0],
                    _activation_candidates=published[1],
                )
            return resolve_global_default_connection(
                storage_provider=storage_provider,
                home=app_home,
                plugin_source_roots=roots,
                connection_type_id=connection_type_id,
                _resolved_connection_type=resolved,
                _source_discovery=None if published is None else published[0],
                _activation_candidates=None if published is None else published[1],
            )

    try:
        with mounted_runtime.open_operation_scope() as scope:
            return scope._run_while_active(inspect)
    except Exception:
        raise ConnectionQueryError("activated connection contracts are unavailable.") from None


class AppConnectionReader:
    def __init__(
        self,
        *,
        app_home: Path | None,
        storage_provider: ConversationStorageProvider,
        plugin_source_roots: Iterable[Path],
        mounted_runtime=None,
    ) -> None:
        if storage_provider is None:
            raise TypeError("HTTP commands require a storage provider.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime

    def list_connections(self) -> ConnectionListProjection:
        try:
            result = list_connections(storage_provider=self._storage_provider, home=self._app_home)
        except ConnectionQueryError:
            raise ConnectionReaderUnavailable("connection records are unavailable.") from None

        if len(result.connections) > MAX_CONNECTION_PROJECTION_RECORDS:
            raise ConnectionReaderUnavailable(
                "connection record count exceeds the bounded HTTP projection."
            )

        records = tuple(
            connection_record_projection_from_result(record) for record in result.connections
        )
        connection_type_ids = tuple(sorted({record.connection_type_id for record in records}))
        defaults = tuple(
            self._default_projection(connection_type_id)
            for connection_type_id in connection_type_ids
        )
        return ConnectionListProjection(
            schema_version=1,
            returned_count=len(records),
            default_count=len(defaults),
            connections=records,
            defaults=defaults,
        )

    def _default_projection(self, connection_type_id: str) -> ConnectionDefaultProjection:
        try:
            resolver = (
                resolve_global_default_connection
                if self._mounted_runtime is None
                else _resolve_mounted_global_default_connection
            )
            result = resolver(
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
                **(
                    {"mounted_runtime": self._mounted_runtime}
                    if self._mounted_runtime is not None
                    else {}
                ),
            )
        except ConnectionQueryError:
            return ConnectionDefaultProjection(
                connection_type_id=connection_type_id,
                connection_id=None,
                available=False,
                reason="default connection state is unavailable",
            )
        return ConnectionDefaultProjection(
            connection_type_id=result.connection_type_id,
            connection_id=result.default_connection_id,
            available=result.available,
            reason=result.reason,
        )


class AppConnectionCommand:
    def __init__(
        self,
        *,
        app_home: Path | None,
        storage_provider: ConversationStorageProvider,
        plugin_source_roots: Iterable[Path],
    ) -> None:
        if storage_provider is None:
            raise TypeError("HTTP commands require a storage provider.")
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        display_name: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionCommandProjection:
        try:
            result = create_connection_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
                display_name=display_name,
                settings=settings,
                secret_refs=secret_refs,
            )
        except ConnectionCommandError as exc:
            raise ConnectionCommandRejected(str(exc)) from None
        projection = connection_command_projection_from_result(result)
        return require_connection_command_projection(projection)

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
    ) -> ConnectionCommandProjection:
        try:
            result = update_connection_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=self._plugin_source_roots,
                connection_id=connection_id,
                display_name=display_name,
                settings=settings,
                secret_refs=secret_refs,
                definition_review=definition_review,
            )
        except ConnectionCommandError as exc:
            raise ConnectionCommandRejected(str(exc)) from None
        projection = connection_command_projection_from_result(result)
        return require_connection_command_projection(projection)

    def disable(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_id: str,
    ) -> ConnectionCommandProjection:
        try:
            result = disable_connection_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                connection_id=connection_id,
            )
        except ConnectionCommandError as exc:
            raise ConnectionCommandRejected(str(exc)) from None
        projection = connection_command_projection_from_result(result)
        return require_connection_command_projection(projection)

    def delete(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_id: str,
    ) -> ConnectionCommandProjection:
        try:
            result = delete_connection_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                connection_id=connection_id,
            )
        except ConnectionCommandError as exc:
            raise ConnectionCommandRejected(str(exc)) from None
        projection = connection_command_projection_from_result(result)
        return require_connection_command_projection(projection)

    def set_global_default(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        connection_type_id: str,
        connection_id: str,
    ) -> ConnectionDefaultCommandProjection:
        try:
            result = set_global_default_connection_from_local_http(
                storage_provider=self._storage_provider,
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                connection_type_id=connection_type_id,
                connection_id=connection_id,
            )
        except ConnectionCommandError as exc:
            raise ConnectionCommandRejected(str(exc)) from None
        projection = connection_command_projection_from_result(result)
        return require_connection_default_command_projection(projection)


def connection_command_projection_from_result(
    result: LocalHttpConnectionCommandResult,
) -> ConnectionCommandProjection | ConnectionDefaultCommandProjection:
    if result.command_name == CONNECTION_DEFAULT_SET_COMMAND:
        default = result.default if isinstance(result.default, ConnectionDefaultResult) else None
        return ConnectionDefaultCommandProjection(
            command_name=result.command_name,
            command_origin=result.command_origin,
            result_state=result.result_state,
            result_reason=result.result_reason,
            idempotency_state=result.idempotency_state,
            idempotency_reason=result.idempotency_reason,
            idempotency_record_state=result.idempotency_record_state,
            idempotency_failure_category=result.idempotency_failure_category,
            idempotency_failure_reason=result.idempotency_failure_reason,
            connection_type_id=default.connection_type_id if default is not None else None,
            connection_id=default.connection_id if default is not None else None,
            set_at=default.set_at if default is not None else None,
        )

    connection = (
        result.connection if isinstance(result.connection, ConnectionCommandResult) else None
    )
    return ConnectionCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        event_type=connection.event_type if connection is not None else None,
        already_disabled=connection.already_disabled if connection is not None else None,
        already_deleted=connection.already_deleted if connection is not None else None,
        connection=(
            connection_record_projection_from_result(connection) if connection is not None else None
        ),
    )


def connection_record_projection_from_result(
    result: ConnectionRecordResult,
) -> ConnectionRecordProjection:
    return ConnectionRecordProjection(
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
    )


def require_connection_command_projection(
    projection: ConnectionCommandProjection | ConnectionDefaultCommandProjection,
) -> ConnectionCommandProjection:
    if not isinstance(projection, ConnectionCommandProjection):
        raise TypeError("expected connection command projection.")
    return projection


def require_connection_default_command_projection(
    projection: ConnectionCommandProjection | ConnectionDefaultCommandProjection,
) -> ConnectionDefaultCommandProjection:
    if not isinstance(projection, ConnectionDefaultCommandProjection):
        raise TypeError("expected connection default command projection.")
    return projection
