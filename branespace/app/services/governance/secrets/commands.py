from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretRef,
    SecretRefValidationError,
    SecretValue,
    secret_deleted_payload,
    secret_stored_payload,
    secret_updated_payload,
)
from branespace.kernel.ports.substrate.secrets import SecretVault, SecretVaultError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.secrets.service import SecretService

from .dtos import SecretCommandResult


class SecretCommandError(RuntimeError):
    """Raised when a trusted local secret command cannot be applied."""


class SecretStoragePreconditionUnavailable(SecretCommandError):
    """Credential storage failed before any write in this secret sequence."""

    def __init__(self) -> None:
        super().__init__("OS credential storage is unavailable. Check the native credential service.")


SECRET_STORE_COMMAND = "kernel.secrets.store"
SECRET_UPDATE_COMMAND = "kernel.secrets.update"
SECRET_DELETE_COMMAND = "kernel.secrets.delete"
SECRET_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)

SECRET_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=SECRET_STORE_COMMAND,
            allowed_origins=SECRET_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=SECRET_UPDATE_COMMAND,
            allowed_origins=SECRET_COMMAND_ALLOWED_ORIGINS,
        ),
        CommandDescriptor(
            name=SECRET_DELETE_COMMAND,
            allowed_origins=SECRET_COMMAND_ALLOWED_ORIGINS,
        ),
    )
)

type SecretOperation = Callable[[SecretService], SecretRef]
type SecretPayloadBuilder = Callable[..., dict[str, object]]

SECRET_COMMAND_DOMAIN_ERRORS = (
    SecretLifecycleValidationError,
    SecretRefValidationError,
)

SECRET_EVENT_RECORD_ERRORS = (
    EventValidationError,
    SecretLifecycleValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


def store_secret(
    *,
    home: Path | None,
    secret_ref: str,
    secret_value: SecretValue | str,
    command_origin: str | None,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
) -> SecretCommandResult:
    return _apply_secret_command(
        command_name=SECRET_STORE_COMMAND,
        event_type=SECRET_STORED_EVENT_TYPE,
        payload_builder=secret_stored_payload,
        home=home,
        secret_ref=secret_ref,
        command_origin=command_origin,
        vault=vault,
        actor_id=actor_id,
        operation=lambda service: service.store_secret(secret_ref, secret_value),
    )


def update_secret(
    *,
    home: Path | None,
    secret_ref: str,
    secret_value: SecretValue | str,
    command_origin: str | None,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
) -> SecretCommandResult:
    return _apply_secret_command(
        command_name=SECRET_UPDATE_COMMAND,
        event_type=SECRET_UPDATED_EVENT_TYPE,
        payload_builder=secret_updated_payload,
        home=home,
        secret_ref=secret_ref,
        command_origin=command_origin,
        vault=vault,
        actor_id=actor_id,
        operation=lambda service: service.update_secret(secret_ref, secret_value),
    )


def delete_secret(
    *,
    home: Path | None,
    secret_ref: str,
    command_origin: str | None,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
) -> SecretCommandResult:
    return _apply_secret_command(
        command_name=SECRET_DELETE_COMMAND,
        event_type=SECRET_DELETED_EVENT_TYPE,
        payload_builder=secret_deleted_payload,
        home=home,
        secret_ref=secret_ref,
        command_origin=command_origin,
        vault=vault,
        actor_id=actor_id,
        operation=lambda service: service.delete_secret(secret_ref),
    )


def _apply_secret_command(
    *,
    command_name: str,
    event_type: str,
    payload_builder: SecretPayloadBuilder,
    home: Path | None,
    secret_ref: str,
    command_origin: str | None,
    vault: SecretVault | None,
    actor_id: str | None,
    operation: SecretOperation,
) -> SecretCommandResult:
    require_secret_command_allowed(command_name, command_origin, actor_id)
    app_home = resolve_home(home)
    _require_initialized_database(app_home)
    service = SecretService(vault=vault if vault is not None else default_secret_vault_registry())

    try:
        normalized_ref = operation(service)
    except SECRET_COMMAND_DOMAIN_ERRORS as exc:
        raise SecretCommandError(str(exc)) from exc
    except SecretVaultError:
        raise SecretCommandError("secret vault operation failed.") from None

    try:
        _append_secret_lifecycle_event(
            app_home=app_home,
            secret_ref=normalized_ref,
            event_type=event_type,
            payload_builder=payload_builder,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    except SECRET_EVENT_RECORD_ERRORS:
        raise SecretCommandError("secret metadata event could not be recorded.") from None

    return SecretCommandResult(
        app_home=app_home,
        secret_ref=str(normalized_ref),
        namespace=normalized_ref.namespace,
        event_type=event_type,
    )


def require_secret_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    origin = command_origin if command_origin is not None else "<missing>"
    try:
        SECRET_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=origin,
                actor_id=actor_id,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise SecretCommandError("secret command is not allowed from this origin.") from None


def _append_secret_lifecycle_event(
    *,
    app_home: Path,
    secret_ref: SecretRef,
    event_type: str,
    payload_builder: SecretPayloadBuilder,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    payload = payload_builder(secret_ref=str(secret_ref), origin=_command_origin(command_origin))
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        with transactions.transaction():
            SQLiteEventStore(connection).append(
                event_type=event_type,
                actor_id=actor_id,
                source=SECRET_EVENT_SOURCE,
                payload=payload,
            )


def _require_initialized_database(app_home: Path) -> None:
    if not database_path(app_home).is_file():
        raise SecretCommandError("Branespace home is not initialized; run `branespace init` first.")


def _command_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")
