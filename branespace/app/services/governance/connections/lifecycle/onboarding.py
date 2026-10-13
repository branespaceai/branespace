from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.governance.secrets import (
    SecretCommandError,
    SecretCommandOutcomeUnknown,
    SecretStoragePreconditionUnavailable,
)
from branespace.app.services.governance.secrets.commands import capture_secret_history
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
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
    ConnectionOrigin,
    ConnectionValidationError,
    connection_created_payload,
    new_connection_id,
    validate_secret_requirement_name,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretRef,
    SecretRefValidationError,
    SecretValue,
    secret_stored_payload,
    secret_updated_payload,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretVault,
    SecretVaultError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.secrets.service import SecretService

from .commands import (
    ConnectionCommandError,
    _resolve_connection_type,
    _validate_settings,
    connection_command_result,
)
from .contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
)
from .dtos import ConnectionOnboardingResult
from .storage import selected_lifecycle_service

CONNECTION_ONBOARD_COMMAND = "kernel.connections.onboard"
READ_ONLY_SECRET_NAMESPACES = frozenset({"env", "dotenv"})
CONNECTION_ONBOARD_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)

CONNECTION_ONBOARD_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CONNECTION_ONBOARD_COMMAND,
            allowed_origins=CONNECTION_ONBOARD_COMMAND_ALLOWED_ORIGINS,
        ),
    )
)

type SecretOperation = Literal["store", "update"]


class ConnectionOnboardingOutcomeUnknown(SecretCommandOutcomeUnknown):
    """Metadata may have committed; generated credentials must remain in custody."""


@dataclass(frozen=True)
class SecretOnboardingPlan:
    requirement_name: str
    secret_ref: SecretRef
    secret_value: SecretValue | None
    operation: SecretOperation | None
    event_type: str | None
    generated: bool


@dataclass(frozen=True)
class PreparedSecrets:
    secret_refs: Mapping[str, str]
    plans: tuple[SecretOnboardingPlan, ...]


def onboard_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_values: Mapping[str, str],
    explicit_secret_refs: Mapping[str, str],
    set_default: bool,
    command_origin: str | None,
    actor_id: str | None = None,
    vault: SecretVault | None = None,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
    _require_default_absent: bool = False,
) -> ConnectionOnboardingResult:
    require_connection_onboard_command_allowed(
        CONNECTION_ONBOARD_COMMAND,
        command_origin,
        actor_id,
    )
    connection_origin = _connection_origin(command_origin)
    secret_origin = _secret_origin(command_origin)
    app_home = resolve_home(home)
    provider = storage_provider
    history = capture_secret_history(provider, expected_history)
    if _require_default_absent and not set_default:
        raise ValueError("default absence custody requires setting the default.")
    plugin_source_roots = tuple(plugin_source_roots)
    try:
        resolved = resolve_activated_connection_type(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            storage_provider=provider,
        )
    except ConnectionContractResolutionError as exc:
        raise ConnectionCommandError(str(exc)) from None
    validated_settings = _validate_settings(settings, resolved.settings_schema)
    connection_id = new_connection_id()
    secret_service = SecretService(
        vault=vault if vault is not None else default_secret_vault_registry()
    )
    prepared = _prepare_secrets(
        service=secret_service,
        connection_id=connection_id,
        secret_values=secret_values,
        explicit_secret_refs=explicit_secret_refs,
        required_names=resolved.required_secret_names,
        allowed_names=resolved.allowed_secret_names,
    )

    _validate_connection_snapshot_before_vault_write(
        connection_id=connection_id,
        display_name=display_name,
        connection_type_id=resolved.connection_type_id,
        declaring_plugin_id=resolved.plugin_id,
        connection_type_digest=resolved.digest,
        settings=validated_settings,
        secret_refs=prepared.secret_refs,
        origin=connection_origin,
    )

    capture_secret_history(provider, history)
    generated_written_refs = _write_secret_values(secret_service, prepared.plans)

    scope = None
    session = None
    try:
        with provider.session() as session, session.transaction() as scope:
            session.history.require_current(history, scope=scope)
            if (
                _require_default_absent
                and session.connections.get_global_default(connection_type_id) is not None
            ):
                raise ConnectionCommandError(
                    "a default connection was created during credential storage."
                )
            current = _resolve_connection_type(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                storage_session=session,
            )
            if current != resolved:
                raise ConnectionCommandError("connection type changed during credential storage.")
            lifecycle_service = selected_lifecycle_service(session, scope)
            secret_event_types = _append_secret_lifecycle_events(
                event_store=session.events,
                plans=prepared.plans,
                origin=secret_origin,
                actor_id=actor_id,
            )
            record = lifecycle_service.create_in_current_transaction(
                connection_id=connection_id,
                display_name=display_name,
                connection_type_id=resolved.connection_type_id,
                declaring_plugin_id=resolved.plugin_id,
                connection_type_digest=resolved.digest,
                settings=validated_settings,
                secret_refs=prepared.secret_refs,
                origin=connection_origin,
                actor_id=actor_id,
            )
            if set_default:
                lifecycle_service.set_global_default_in_current_transaction(
                    connection_type_id=resolved.connection_type_id,
                    connection_id=connection_id,
                    origin=connection_origin,
                    actor_id=actor_id,
                )
    except TransactionOutcomeUnknownError:
        raise ConnectionOnboardingOutcomeUnknown() from None
    except Exception:
        if scope is not None:
            try:
                session.transactions.require_rolled_back(scope)
            except TransactionError:
                raise ConnectionOnboardingOutcomeUnknown() from None
        _cleanup_generated_refs(secret_service, generated_written_refs)
        if any(plan.operation is not None for plan in prepared.plans):
            raise ConnectionOnboardingOutcomeUnknown() from None
        raise SecretCommandError("connection onboarding metadata could not be recorded.") from None

    result = connection_command_result(record, event_type=CONNECTION_CREATED_EVENT_TYPE)
    return ConnectionOnboardingResult(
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
        event_type=result.event_type,
        already_disabled=result.already_disabled,
        already_deleted=result.already_deleted,
        secret_event_types=secret_event_types,
        default_set=set_default,
    )


def require_connection_onboard_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    origin = command_origin if command_origin is not None else "<missing>"
    try:
        CONNECTION_ONBOARD_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=origin,
                actor_id=actor_id,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise SecretCommandError(
            "connection onboarding command is not allowed from this origin."
        ) from None


def _prepare_secrets(
    *,
    service: SecretService,
    connection_id: str,
    secret_values: Mapping[str, str],
    explicit_secret_refs: Mapping[str, str],
    required_names: frozenset[str],
    allowed_names: frozenset[str],
) -> PreparedSecrets:
    normalized_values = _normalize_secret_values(secret_values)
    normalized_explicit_refs = _normalize_explicit_secret_refs(explicit_secret_refs)
    provided_names = frozenset(normalized_values) | frozenset(normalized_explicit_refs)
    unknown_names = provided_names - allowed_names
    if unknown_names:
        raise ConnectionCommandError(f"unknown secret requirement: {_format_names(unknown_names)}")
    missing_names = required_names - provided_names
    if missing_names:
        raise ConnectionCommandError(f"missing required secret: {_format_names(missing_names)}")

    plans: list[SecretOnboardingPlan] = []
    connection_secret_refs: dict[str, str] = {}
    for requirement_name in sorted(allowed_names):
        secret_value = normalized_values.get(requirement_name)
        explicit_ref = normalized_explicit_refs.get(requirement_name)
        if secret_value is None and explicit_ref is None:
            continue
        plan = _prepare_secret_requirement(
            service=service,
            connection_id=connection_id,
            requirement_name=requirement_name,
            secret_value=secret_value,
            explicit_ref=explicit_ref,
        )
        plans.append(plan)
        connection_secret_refs[requirement_name] = str(plan.secret_ref)

    return PreparedSecrets(secret_refs=connection_secret_refs, plans=tuple(plans))


def _normalize_secret_values(secret_values: Mapping[str, str]) -> dict[str, SecretValue]:
    normalized: dict[str, SecretValue] = {}
    for requirement_name, raw_value in secret_values.items():
        normalized_name = _validate_requirement_name_for_onboarding(requirement_name)
        try:
            normalized[normalized_name] = SecretValue(raw_value)
        except SecretLifecycleValidationError:
            raise SecretCommandError("secret value is invalid.") from None
    return normalized


def _normalize_explicit_secret_refs(
    explicit_secret_refs: Mapping[str, str],
) -> dict[str, SecretRef]:
    normalized: dict[str, SecretRef] = {}
    for requirement_name, raw_ref in explicit_secret_refs.items():
        normalized_name = _validate_requirement_name_for_onboarding(requirement_name)
        try:
            normalized[normalized_name] = SecretRef.parse(raw_ref)
        except SecretRefValidationError:
            raise ConnectionCommandError("secret ref is invalid.") from None
    return normalized


def _prepare_secret_requirement(
    *,
    service: SecretService,
    connection_id: str,
    requirement_name: str,
    secret_value: SecretValue | None,
    explicit_ref: SecretRef | None,
) -> SecretOnboardingPlan:
    if explicit_ref is not None and secret_value is None:
        _require_existing_secret_ref(service, explicit_ref)
        return SecretOnboardingPlan(
            requirement_name=requirement_name,
            secret_ref=explicit_ref,
            secret_value=None,
            operation=None,
            event_type=None,
            generated=False,
        )

    if explicit_ref is not None and secret_value is not None:
        if explicit_ref.namespace in READ_ONLY_SECRET_NAMESPACES:
            raise SecretCommandError("secret namespace is read-only.") from None
        operation, event_type = _explicit_write_operation(service, explicit_ref)
        return SecretOnboardingPlan(
            requirement_name=requirement_name,
            secret_ref=explicit_ref,
            secret_value=secret_value,
            operation=operation,
            event_type=event_type,
            generated=False,
        )

    if secret_value is None:
        raise ConnectionCommandError(f"missing required secret: {requirement_name}")

    generated_ref = SecretRef(namespace="os", name=f"{connection_id}.{requirement_name}")
    return SecretOnboardingPlan(
        requirement_name=requirement_name,
        secret_ref=generated_ref,
        secret_value=secret_value,
        operation="store",
        event_type=SECRET_STORED_EVENT_TYPE,
        generated=True,
    )


def _require_existing_secret_ref(service: SecretService, secret_ref: SecretRef) -> None:
    try:
        exists = service.has_secret(secret_ref)
    except SecretBackendPreconditionUnavailable:
        raise SecretStoragePreconditionUnavailable() from None
    except SecretVaultError:
        raise SecretCommandError("secret vault operation failed.") from None
    if not exists:
        raise SecretCommandError("secret ref does not exist.") from None


def _explicit_write_operation(
    service: SecretService,
    secret_ref: SecretRef,
) -> tuple[SecretOperation, str]:
    try:
        exists = service.has_secret(secret_ref)
    except SecretBackendPreconditionUnavailable:
        raise SecretStoragePreconditionUnavailable() from None
    except SecretVaultError:
        raise SecretCommandError("secret vault operation failed.") from None
    if exists:
        return "update", SECRET_UPDATED_EVENT_TYPE
    return "store", SECRET_STORED_EVENT_TYPE


def _write_secret_values(
    service: SecretService,
    plans: tuple[SecretOnboardingPlan, ...],
) -> tuple[SecretRef, ...]:
    generated_written_refs: list[SecretRef] = []
    completed_mutations = 0
    try:
        for plan in plans:
            if plan.operation is None:
                continue
            if plan.secret_value is None:
                raise SecretCommandError("secret value is invalid.")
            if plan.operation == "store":
                service.store_secret(plan.secret_ref, plan.secret_value)
            else:
                service.update_secret(plan.secret_ref, plan.secret_value)
            completed_mutations += 1
            if plan.generated:
                generated_written_refs.append(plan.secret_ref)
    except Exception as error:
        _cleanup_generated_refs(service, tuple(generated_written_refs))
        if isinstance(error, SecretBackendPreconditionUnavailable) and completed_mutations == 0:
            raise SecretStoragePreconditionUnavailable() from None
        raise ConnectionOnboardingOutcomeUnknown() from None
    return tuple(generated_written_refs)


def _append_secret_lifecycle_events(
    *,
    event_store: ConversationEventStore,
    plans: tuple[SecretOnboardingPlan, ...],
    origin: SecretOrigin,
    actor_id: str | None,
) -> tuple[str, ...]:
    event_types: list[str] = []
    for plan in plans:
        if plan.event_type is None:
            continue
        payload = _secret_event_payload(plan, origin=origin)
        event_store.append(
            event_type=plan.event_type,
            actor_id=actor_id,
            source=SECRET_EVENT_SOURCE,
            payload=payload,
        )
        event_types.append(plan.event_type)
    return tuple(event_types)


def _secret_event_payload(
    plan: SecretOnboardingPlan,
    *,
    origin: SecretOrigin,
) -> Mapping[str, Any]:
    payload_builder = (
        secret_updated_payload
        if plan.event_type == SECRET_UPDATED_EVENT_TYPE
        else secret_stored_payload
    )
    if plan.generated:
        return payload_builder(
            secret_ref=str(plan.secret_ref),
            connection_id=plan.secret_ref.name.partition(".")[0],
            requirement_name=plan.requirement_name,
            origin=origin,
        )
    return payload_builder(secret_ref=str(plan.secret_ref), origin=origin)


def _cleanup_generated_refs(service: SecretService, refs: tuple[SecretRef, ...]) -> None:
    for secret_ref in refs:
        try:
            service.delete_secret(secret_ref)
        except Exception:
            continue


def _validate_requirement_name_for_onboarding(value: Any) -> str:
    try:
        return validate_secret_requirement_name(value)
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _validate_connection_snapshot_before_vault_write(
    *,
    connection_id: str,
    display_name: str,
    connection_type_id: str,
    declaring_plugin_id: str,
    connection_type_digest: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    origin: ConnectionOrigin,
) -> None:
    try:
        connection_created_payload(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
            origin=origin,
        )
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _connection_origin(command_origin: str | None) -> ConnectionOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return ConnectionOrigin(surface=surface, authority="trusted_local_command")


def _secret_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")


def _format_names(names: frozenset[str]) -> str:
    return ", ".join(sorted(names))
