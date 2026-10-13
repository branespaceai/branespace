from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_optional_actor_id,
)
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
    SecretValueValidationError,
    secret_deleted_payload,
    secret_stored_payload,
    secret_updated_payload,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretVault,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.secrets.service import SecretService

from .dtos import SecretCommandResult


class SecretCommandError(RuntimeError):
    """Raised when a trusted local secret command cannot be applied."""


class SecretMetadataUnavailable(SecretCommandError):
    """Selected metadata cannot admit this command before its vault effect."""


class SecretCommandOutcomeUnknown(SecretCommandError):
    """A vault mutation was entered without a confirmed matching metadata result."""

    def __init__(self) -> None:
        super().__init__("secret command outcome is unknown; inspect before another command.")


class SecretStoragePreconditionUnavailable(SecretCommandError):
    """Credential storage failed before any write in this secret sequence."""

    def __init__(self) -> None:
        super().__init__(
            "OS credential storage is unavailable. Check the native credential service."
        )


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
    SecretValueValidationError,
)


def store_secret(
    *,
    home: Path | None,
    secret_ref: str,
    secret_value: SecretValue | str,
    command_origin: str | None,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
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
        storage_provider=storage_provider,
        expected_history=expected_history,
        actor_id=actor_id,
        operation=lambda service: service.store_secret(secret_ref, secret_value),
    )


def update_secret(
    *,
    home: Path | None,
    secret_ref: str,
    secret_value: SecretValue | str,
    command_origin: str | None,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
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
        storage_provider=storage_provider,
        expected_history=expected_history,
        actor_id=actor_id,
        operation=lambda service: service.update_secret(secret_ref, secret_value),
    )


def delete_secret(
    *,
    home: Path | None,
    secret_ref: str,
    command_origin: str | None,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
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
        storage_provider=storage_provider,
        expected_history=expected_history,
        actor_id=actor_id,
        operation=lambda service: service.delete_secret(secret_ref),
    )


def capture_secret_history(
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> CoreHistoryAdmission:
    """Capture this command's admitted history without retaining an open session."""
    if storage_provider is None:
        raise TypeError("secret commands require a storage provider.")
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            if expected_history is not None:
                return session.history.require_current(expected_history)
            return session.history.current()
    except Exception:
        raise SecretMetadataUnavailable(
            "selected secret metadata storage is unavailable."
        ) from None


def _apply_secret_command(
    *,
    command_name: str,
    event_type: str,
    payload_builder: SecretPayloadBuilder,
    home: Path | None,
    secret_ref: str,
    command_origin: str | None,
    vault: SecretVault,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    actor_id: str | None,
    operation: SecretOperation,
) -> SecretCommandResult:
    require_secret_command_allowed(command_name, command_origin, actor_id)
    if vault is None:
        raise TypeError("secret commands require a vault.")
    app_home = resolve_home(home)
    service = SecretService(vault=vault)
    try:
        normalized_ref = service.normalize_ref(secret_ref)
        payload_builder(secret_ref=str(normalized_ref), origin=_command_origin(command_origin))
        validate_optional_actor_id(actor_id)
    except (*SECRET_COMMAND_DOMAIN_ERRORS, EventValidationError) as exc:
        raise SecretCommandError(str(exc)) from None
    history = capture_secret_history(storage_provider, expected_history)

    # The vault is an external effect: no database session/transaction spans it.
    try:
        normalized_ref = operation(service)
    except SECRET_COMMAND_DOMAIN_ERRORS as exc:
        raise SecretCommandError(str(exc)) from None
    except SecretBackendPreconditionUnavailable:
        raise SecretStoragePreconditionUnavailable() from None
    except Exception:
        raise SecretCommandOutcomeUnknown() from None

    try:
        _append_secret_lifecycle_event(
            storage_provider=storage_provider,
            expected_history=history,
            secret_ref=normalized_ref,
            event_type=event_type,
            payload_builder=payload_builder,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    except Exception:
        raise SecretCommandOutcomeUnknown() from None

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
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    secret_ref: SecretRef,
    event_type: str,
    payload_builder: SecretPayloadBuilder,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    payload = payload_builder(secret_ref=str(secret_ref), origin=_command_origin(command_origin))
    with storage_provider.session() as session, session.transaction() as scope:
        session.history.require_current(expected_history, scope=scope)
        session.events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=SECRET_EVENT_SOURCE,
            payload=payload,
        )


def _command_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")
