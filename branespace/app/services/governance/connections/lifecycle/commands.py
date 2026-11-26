from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    OAuthDisconnectOutcomeUnknown,
    OAuthDisconnectUnavailable,
    disconnect_oauth_authorization,
)
from branespace.app.services.governance.secrets import SecretCommandError
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    connection_binding_digest,
    new_connection_id,
    validate_connection_id,
    validate_secret_ref_map,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.secrets import (
    SecretLifecycleValidationError,
    SecretOrigin,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type_in_session,
    validate_connection_settings_against_schema,
)
from .dtos import (
    ConnectionCommandResult,
    ConnectionDefaultResult,
)
from .secret_cleanup import (
    SecretCleanupVault,
    delete_connection_with_secret_events,
    delete_owned_generated_secret_refs,
    owned_generated_secret_refs_for_record,
    resolve_secret_cleanup_vault,
)
from .storage import connection_storage, selected_lifecycle_service


class ConnectionCommandError(RuntimeError):
    """Raised when a connection command cannot be applied."""


class ConnectionCommandOutcomeUnknown(ConnectionCommandError):
    """The command's durable transaction outcome was not confirmed."""


CONNECTION_CREATE_COMMAND = "kernel.connections.create"
CONNECTION_UPDATE_COMMAND = "kernel.connections.update"
CONNECTION_DISABLE_COMMAND = "kernel.connections.disable"
CONNECTION_DELETE_COMMAND = "kernel.connections.delete"
CONNECTION_DEFAULT_SET_COMMAND = "kernel.connections.default_set"
CONNECTION_COMMAND_OPERATION_ERRORS = (
    ConnectionValidationError,
    CoreStorageUnavailable,
    ConversationStorageError,
    TransactionError,
)
CONNECTION_SECRET_DELETE_METADATA_ERRORS = (
    EventValidationError,
    SecretLifecycleValidationError,
    *CONNECTION_COMMAND_OPERATION_ERRORS,
)
CONNECTION_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)

CONNECTION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CONNECTION_CREATE_COMMAND,
            allowed_origins=CONNECTION_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=CONNECTION_UPDATE_COMMAND,
            allowed_origins=CONNECTION_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=CONNECTION_DISABLE_COMMAND,
            allowed_origins=CONNECTION_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=CONNECTION_DELETE_COMMAND,
            allowed_origins=CONNECTION_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=CONNECTION_DEFAULT_SET_COMMAND,
            allowed_origins=CONNECTION_COMMAND_ALLOWED_ORIGINS,
        ),
    )
)


def create_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider,
) -> ConnectionCommandResult:
    require_connection_command_allowed(CONNECTION_CREATE_COMMAND, command_origin, actor_id)
    app_home = resolve_home(home)
    provider = connection_storage(storage_provider)

    try:
        with provider.session() as session, session.transaction() as scope:
            resolved = _resolve_connection_type(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                storage_session=session,
            )
            validated_settings = _validate_settings(settings, resolved.settings_schema)
            validated_secret_refs = _validate_secret_refs(
                secret_refs,
                required_names=resolved.required_secret_names,
                allowed_names=resolved.allowed_secret_names,
            )
            service = selected_lifecycle_service(session, scope)
            record = service.create_in_current_transaction(
                connection_id=new_connection_id(),
                display_name=display_name,
                connection_type_id=resolved.connection_type_id,
                declaring_plugin_id=resolved.plugin_id,
                connection_type_digest=resolved.digest,
                settings=validated_settings,
                secret_refs=validated_secret_refs,
                origin=_command_origin(command_origin),
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError:
        raise ConnectionCommandOutcomeUnknown("connection command outcome is unknown.") from None
    except CONNECTION_COMMAND_OPERATION_ERRORS as exc:
        raise ConnectionCommandError(str(exc)) from exc

    return connection_command_result(record, event_type=CONNECTION_CREATED_EVENT_TYPE)


def update_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    definition_review: Mapping[str, str] | None = None,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider,
) -> ConnectionCommandResult:
    require_connection_command_allowed(CONNECTION_UPDATE_COMMAND, command_origin, actor_id)
    app_home = resolve_home(home)
    provider = connection_storage(storage_provider)
    normalized_connection_id = _validate_connection_id_for_command(connection_id)

    try:
        with provider.session() as session, session.transaction() as scope:
            store = session.connections
            existing = store.get(normalized_connection_id)
            if existing is None:
                raise ConnectionCommandError(f"connection not found: {normalized_connection_id}.")
            resolved = _resolve_connection_type(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=existing.connection_type_id,
                storage_session=session,
            )
            if definition_review is not None:
                submitted = replace(existing, settings=settings, secret_refs=secret_refs)
                current_review = {
                    "saved_digest": existing.connection_type_digest,
                    "current_digest": resolved.digest,
                    "updated_at": existing.updated_at,
                }
                if (
                    existing.status is not ConnectionStatus.ACTIVE
                    or display_name != existing.display_name
                    or definition_review != current_review
                    or connection_binding_digest(submitted) != connection_binding_digest(existing)
                ):
                    raise ConnectionCommandError(
                        "The reviewed connection or its definition changed."
                    )
            validated_settings = _validate_settings(settings, resolved.settings_schema)
            validated_secret_refs = _validate_secret_refs(
                secret_refs,
                required_names=resolved.required_secret_names,
                allowed_names=resolved.allowed_secret_names,
            )
            service = selected_lifecycle_service(session, scope)
            record = service.update(
                connection_id=normalized_connection_id,
                display_name=display_name,
                connection_type_id=existing.connection_type_id,
                declaring_plugin_id=resolved.plugin_id,
                connection_type_digest=resolved.digest,
                settings=validated_settings,
                secret_refs=validated_secret_refs,
                origin=_command_origin(command_origin),
                actor_id=actor_id,
            )
    except ConnectionCommandError:
        raise
    except TransactionOutcomeUnknownError:
        raise ConnectionCommandOutcomeUnknown("connection command outcome is unknown.") from None
    except CONNECTION_COMMAND_OPERATION_ERRORS as exc:
        raise ConnectionCommandError(str(exc)) from exc

    return connection_command_result(record, event_type=CONNECTION_UPDATED_EVENT_TYPE)


def disable_connection(
    *,
    home: Path | None,
    connection_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider,
) -> ConnectionCommandResult:
    require_connection_command_allowed(CONNECTION_DISABLE_COMMAND, command_origin, actor_id)
    provider = connection_storage(storage_provider)

    try:
        with provider.session() as session:
            service = selected_lifecycle_service(session)
            result = service.disable(
                connection_id=connection_id,
                origin=_command_origin(command_origin),
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError:
        raise ConnectionCommandOutcomeUnknown("connection command outcome is unknown.") from None
    except CONNECTION_COMMAND_OPERATION_ERRORS as exc:
        raise ConnectionCommandError(str(exc)) from exc

    if result.record is None:
        raise ConnectionCommandError(f"connection not found: {connection_id}.")
    event_type = None
    if not result.already_disabled and not result.already_deleted:
        event_type = CONNECTION_DISABLED_EVENT_TYPE
    return connection_command_result(
        result.record,
        event_type=event_type,
        already_disabled=result.already_disabled,
        already_deleted=result.already_deleted,
    )


def delete_connection(
    *,
    home: Path | None,
    connection_id: str,
    command_origin: str | None,
    vault: SecretCleanupVault | None = None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider,
) -> ConnectionCommandResult:
    require_connection_command_allowed(CONNECTION_DELETE_COMMAND, command_origin, actor_id)
    app_home = resolve_home(home)
    provider = connection_storage(storage_provider)
    normalized_connection_id = _validate_connection_id_for_command(connection_id)

    def prohibited(*_):
        raise ConnectionCommandError("connection deletion cannot admit authorization.")

    try:
        with provider.session(readonly=True) as session, session.read_snapshot():
            existing = session.connections.get(normalized_connection_id)
            if existing is None:
                raise ConnectionCommandError(f"connection not found: {normalized_connection_id}.")
        try:
            authorization = disconnect_oauth_authorization(
                home=app_home, connection_id=normalized_connection_id, storage_provider=provider
            )
        except OAuthDisconnectOutcomeUnknown:
            raise ConnectionCommandOutcomeUnknown("OAuth cleanup outcome is unknown.") from None
        except OAuthDisconnectUnavailable:
            raise ConnectionCommandError(
                "OAuth credential cleanup could not be completed."
            ) from None
        if authorization is not None and authorization.lifecycle.state != "disconnected":
            raise ConnectionCommandError(
                "OAuth cleanup is pending; the connection has not been deleted."
            )
        with provider.session() as session, session.transaction() as scope:
            existing = session.connections.get(normalized_connection_id)
            if existing is None:
                raise ConnectionCommandError(f"connection not found: {normalized_connection_id}.")
            journal = session.authorization_ceremony_store(
                require_parents_current=prohibited,
                require_presenter_decision=prohibited,
                require_coordinator_start=prohibited,
            )
            journal.require_connection_custody_removed(
                scope=scope, connection_id=normalized_connection_id
            )
            owned_secret_refs = owned_generated_secret_refs_for_record(
                existing, event_store=session.events
            )
            service = selected_lifecycle_service(session, scope)
            if existing.status is ConnectionStatus.DELETED:
                result = service.delete_in_current_transaction(
                    connection_id=normalized_connection_id,
                    origin=_command_origin(command_origin),
                    actor_id=actor_id,
                )
            else:
                result = delete_connection_with_secret_events(
                    storage_session=session,
                    scope=scope,
                    service=service,
                    owned_secret_refs=owned_secret_refs,
                    connection_id=normalized_connection_id,
                    connection_origin=_command_origin(command_origin),
                    secret_origin=_secret_command_origin(command_origin),
                    actor_id=actor_id,
                )
        if owned_secret_refs:
            delete_owned_generated_secret_refs(
                owned_secret_refs, vault=resolve_secret_cleanup_vault(vault)
            )
    except TransactionOutcomeUnknownError:
        raise ConnectionCommandOutcomeUnknown("connection delete outcome is unknown.") from None
    except AuthorizationCeremonyConflict:
        raise ConnectionCommandError(
            "OAuth custody changed; connection deletion remains pending."
        ) from None
    except SecretCommandError as exc:
        raise ConnectionCommandError(str(exc)) from None
    except ConnectionCommandError:
        raise
    except CONNECTION_SECRET_DELETE_METADATA_ERRORS:
        raise ConnectionCommandError("connection delete metadata could not be recorded.") from None

    if result.record is None:
        raise ConnectionCommandError(f"connection not found: {normalized_connection_id}.")
    return connection_command_result(
        result.record,
        event_type=None if result.already_deleted else CONNECTION_DELETED_EVENT_TYPE,
        already_deleted=result.already_deleted,
    )


def set_global_default_connection(
    *,
    home: Path | None,
    connection_type_id: str,
    connection_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider,
) -> ConnectionDefaultResult:
    require_connection_command_allowed(CONNECTION_DEFAULT_SET_COMMAND, command_origin, actor_id)
    provider = connection_storage(storage_provider)

    try:
        with provider.session() as session:
            service = selected_lifecycle_service(session)
            record = service.set_global_default(
                connection_type_id=connection_type_id,
                connection_id=connection_id,
                origin=_command_origin(command_origin),
                actor_id=actor_id,
            )
    except TransactionOutcomeUnknownError:
        raise ConnectionCommandOutcomeUnknown("connection command outcome is unknown.") from None
    except CONNECTION_COMMAND_OPERATION_ERRORS as exc:
        raise ConnectionCommandError(str(exc)) from exc

    _ = CONNECTION_DEFAULT_SET_EVENT_TYPE
    return connection_default_result(record)


def require_connection_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        CONNECTION_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _resolve_connection_type(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    storage_session: ConversationStorageSession,
):
    try:
        return resolve_activated_connection_type_in_session(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            storage_session=storage_session,
        )
    except ConnectionContractResolutionError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _validate_settings(
    settings: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    try:
        return validate_connection_settings_against_schema(settings, schema)
    except ConnectionContractResolutionError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _validate_secret_refs(
    secret_refs: Mapping[str, str],
    *,
    required_names: frozenset[str],
    allowed_names: frozenset[str],
) -> Mapping[str, str]:
    try:
        return validate_secret_ref_map(
            secret_refs,
            required_names=required_names,
            allowed_names=allowed_names,
        )
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _validate_connection_id_for_command(connection_id: str) -> str:
    try:
        return validate_connection_id(connection_id)
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def connection_command_result(
    record: ConnectionRecord,
    *,
    event_type: str | None,
    already_disabled: bool = False,
    already_deleted: bool = False,
) -> ConnectionCommandResult:
    return ConnectionCommandResult(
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


def _command_origin(command_origin: str | None) -> ConnectionOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return ConnectionOrigin(surface=surface, authority="trusted_local_command")


def _secret_command_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")
