from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.governance.connections import (
    CONNECTION_ONBOARD_COMMAND,
    DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
    ConnectionCommandError,
    ConnectionOnboardingResult,
    DefaultConnectionCredentialConfigureResult,
    DefaultConnectionCredentialError,
    DefaultConnectionCredentialOutcomeUnknown,
    DefaultConnectionCredentialUnavailable,
    configure_default_connection_credential,
    onboard_connection,
    resolve_default_connection_credential_contract,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    validate_connection_settings_non_secret_metadata,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.governance.local_access.http_setup import (
    IDEMPOTENCY_TTL,
    setup_request_digest,
    timestamp_string,
    utc_now,
)
from branespace.app.services.governance.secrets import (
    SecretCommandError,
    SecretCommandOutcomeUnknown,
    SecretCommandResult,
    delete_secret,
    store_secret,
    update_secret,
)
from branespace.app.services.governance.secrets.commands import (
    SECRET_DELETE_COMMAND,
    SECRET_STORE_COMMAND,
    SECRET_UPDATE_COMMAND,
    capture_secret_history,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.connections import (
    ConnectionValidationError,
    validate_secret_ref_map,
    validate_secret_requirement_name,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretRefValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos import LocalHttpSecretCommandResult

SECRET_COMMAND_FAILURE_CATEGORY = "secret_command"
CONNECTION_ONBOARDING_FAILURE_CATEGORY = "connection_onboarding"
DEFAULT_CONNECTION_CREDENTIAL_FAILURE_CATEGORY = "default_connection_credential"
COMMAND_FAILURE_REASON = "command_failed"


def store_secret_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    secret_value: str,
    vault: SecretVault,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    normalized_ref = _secret_ref_payload(secret_ref)
    payload = {"secret_ref": normalized_ref, "secret_value": secret_value}
    return _run_secret_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_STORE_COMMAND,
        payload=payload,
        operation=lambda history: store_secret(
            expected_history=history,
            storage_provider=storage_provider,
            home=home,
            secret_ref=normalized_ref,
            secret_value=secret_value,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def update_secret_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    secret_value: str,
    vault: SecretVault,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    normalized_ref = _secret_ref_payload(secret_ref)
    payload = {"secret_ref": normalized_ref, "secret_value": secret_value}
    return _run_secret_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_UPDATE_COMMAND,
        payload=payload,
        operation=lambda history: update_secret(
            expected_history=history,
            storage_provider=storage_provider,
            home=home,
            secret_ref=normalized_ref,
            secret_value=secret_value,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def delete_secret_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    vault: SecretVault,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    normalized_ref = _secret_ref_payload(secret_ref)
    payload = {"secret_ref": normalized_ref}
    return _run_secret_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_DELETE_COMMAND,
        payload=payload,
        operation=lambda history: delete_secret(
            expected_history=history,
            storage_provider=storage_provider,
            home=home,
            secret_ref=normalized_ref,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def onboard_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_values: Mapping[str, str],
    explicit_secret_refs: Mapping[str, str],
    set_default: bool,
    vault: SecretVault,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    settings_payload = _onboarding_settings_payload(settings)
    secret_values_payload = _secret_values_payload(secret_values)
    explicit_secret_refs_payload = _explicit_secret_refs_payload(explicit_secret_refs)
    payload = {
        "connection_type_id": connection_type_id,
        "display_name": display_name,
        "settings": settings_payload,
        "secret_values": secret_values_payload,
        "explicit_secret_refs": explicit_secret_refs_payload,
        "set_default": set_default,
    }
    return _run_onboarding_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        payload=payload,
        operation=lambda history: onboard_connection(
            expected_history=history,
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            display_name=display_name,
            settings=settings_payload,
            secret_values=secret_values_payload,
            explicit_secret_refs=explicit_secret_refs_payload,
            set_default=set_default,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
            vault=vault,
        ),
        clock=clock,
    )


def configure_default_connection_credential_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    requirement_name: str,
    secret_value: str,
    vault: SecretVault,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    resolved, normalized_requirement = resolve_default_connection_credential_contract(
        storage_provider=storage_provider,
        home=home,
        plugin_source_roots=source_roots,
        connection_type_id=connection_type_id,
        requirement_name=requirement_name,
    )
    canonical_connection_type_id = resolved.connection_type_id
    payload = {
        "connection_type_id": canonical_connection_type_id,
        "requirement_name": normalized_requirement,
    }
    return _run_default_connection_credential_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        payload=payload,
        operation=lambda history: configure_default_connection_credential(
            expected_history=history,
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=source_roots,
            connection_type_id=canonical_connection_type_id,
            requirement_name=normalized_requirement,
            secret_value=secret_value,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def _scope(command_name: str, authority_scope: str) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
    )


def _secret_ref_payload(secret_ref: str) -> str:
    try:
        return str(SecretRef.parse(secret_ref))
    except SecretRefValidationError as exc:
        raise SecretCommandError(str(exc)) from exc


def _onboarding_settings_payload(settings: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        return validate_connection_settings_non_secret_metadata(settings)
    except ConnectionContractResolutionError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _secret_values_payload(secret_values: Mapping[str, str]) -> Mapping[str, str]:
    values: dict[str, str] = {}
    for requirement_name, secret_value in secret_values.items():
        try:
            normalized_name = validate_secret_requirement_name(requirement_name)
        except ConnectionValidationError as exc:
            raise ConnectionCommandError(str(exc)) from exc
        if not isinstance(secret_value, str):
            raise ConnectionCommandError("secret value must be a string.")
        values[normalized_name] = secret_value
    return values


def _explicit_secret_refs_payload(secret_refs: Mapping[str, str]) -> Mapping[str, str]:
    try:
        return validate_secret_ref_map(secret_refs)
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _reserve(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    payload: Mapping[str, Any],
    clock: Callable[[], datetime],
) -> CommandIdempotencyReservationResult:
    request_digest = setup_request_digest(scope=scope, payload=payload)
    now = clock()
    return reserve_command_idempotency(
        expected_history=expected_history,
        storage_provider=storage_provider,
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=None,
        invocation_id=None,
        now=timestamp_string(now),
        expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
    )


def _run_secret_command(
    *,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    command_name: str,
    payload: Mapping[str, Any],
    operation: Callable[[CoreHistoryAdmission], SecretCommandResult],
    clock: Callable[[], datetime],
) -> LocalHttpSecretCommandResult:
    scope = _scope(command_name, authority_scope)
    history = capture_secret_history(storage_provider)
    reservation = _reserve(
        expected_history=history,
        storage_provider=storage_provider,
        scope=scope,
        idempotency_key=idempotency_key,
        payload=payload,
        clock=clock,
    )

    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_or_conflict_result(
            command_name=command_name,
            reservation=reservation,
        )

    try:
        operation_result = operation(history)
    except SecretCommandOutcomeUnknown:
        return _secret_outcome_unknown_result(command_name, reservation)
    except SecretCommandError as exc:
        _fail_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=SECRET_COMMAND_FAILURE_CATEGORY,
            clock=clock,
        )
        raise exc from None

    try:
        completed = _complete_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            clock=clock,
        )
    except CommandIdempotencyCommandError:
        return _secret_outcome_unknown_result(command_name, reservation)
    return _completed_result(
        command_name=command_name,
        reservation=reservation,
        record=completed,
        secret=operation_result,
        onboarding=None,
        result_reason="secret command completed.",
    )


def _run_onboarding_command(
    *,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    payload: Mapping[str, Any],
    operation: Callable[[CoreHistoryAdmission], ConnectionOnboardingResult],
    clock: Callable[[], datetime],
) -> LocalHttpSecretCommandResult:
    command_name = CONNECTION_ONBOARD_COMMAND
    scope = _scope(command_name, authority_scope)
    history = capture_secret_history(storage_provider)
    reservation = _reserve(
        expected_history=history,
        storage_provider=storage_provider,
        scope=scope,
        idempotency_key=idempotency_key,
        payload=payload,
        clock=clock,
    )

    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_or_conflict_result(
            command_name=command_name,
            reservation=reservation,
        )

    try:
        operation_result = operation(history)
    except ConnectionCommandError as exc:
        _fail_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=CONNECTION_ONBOARDING_FAILURE_CATEGORY,
            clock=clock,
        )
        raise ConnectionCommandError(str(exc)) from None
    except SecretCommandOutcomeUnknown:
        return _secret_outcome_unknown_result(command_name, reservation)
    except SecretCommandError as exc:
        _fail_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=CONNECTION_ONBOARDING_FAILURE_CATEGORY,
            clock=clock,
        )
        raise exc from None

    try:
        completed = _complete_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            clock=clock,
        )
    except CommandIdempotencyCommandError:
        return _secret_outcome_unknown_result(command_name, reservation)
    return _completed_result(
        command_name=command_name,
        reservation=reservation,
        record=completed,
        secret=None,
        onboarding=operation_result,
        result_reason="connection onboarding completed.",
    )


def _run_default_connection_credential_command(
    *,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    payload: Mapping[str, Any],
    operation: Callable[[CoreHistoryAdmission], DefaultConnectionCredentialConfigureResult],
    clock: Callable[[], datetime],
) -> LocalHttpSecretCommandResult:
    command_name = DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND
    scope = _scope(command_name, authority_scope)
    history = capture_secret_history(storage_provider)
    reservation = _reserve(
        expected_history=history,
        storage_provider=storage_provider,
        scope=scope,
        idempotency_key=idempotency_key,
        payload=payload,
        clock=clock,
    )

    if reservation.state in {
        CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
        CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
    }:
        return _default_connection_credential_outcome_unknown_result(reservation)
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_or_conflict_result(
            command_name=command_name,
            reservation=reservation,
        )

    try:
        operation_result = operation(history)
    except DefaultConnectionCredentialOutcomeUnknown:
        return _default_connection_credential_outcome_unknown_result(reservation)
    except DefaultConnectionCredentialUnavailable as exc:
        _fail_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=DEFAULT_CONNECTION_CREDENTIAL_FAILURE_CATEGORY,
            clock=clock,
        )
        raise DefaultConnectionCredentialUnavailable(str(exc)) from None
    except DefaultConnectionCredentialError as exc:
        _fail_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=DEFAULT_CONNECTION_CREDENTIAL_FAILURE_CATEGORY,
            clock=clock,
        )
        raise DefaultConnectionCredentialError(str(exc)) from None

    try:
        completed = _complete_idempotency(
            expected_history=history,
            storage_provider=storage_provider,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            clock=clock,
        )
    except CommandIdempotencyCommandError:
        return _default_connection_credential_outcome_unknown_result(reservation)
    return _completed_result(
        command_name=command_name,
        reservation=reservation,
        record=completed,
        secret=None,
        onboarding=None,
        default_credential=operation_result,
        result_reason="default connection credential command completed.",
    )


def _secret_outcome_unknown_result(command_name, reservation):
    record = reservation.record
    return LocalHttpSecretCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="outcome_unknown",
        result_reason="secret command outcome is unknown; inspect before another command.",
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        secret=None,
    )


def _default_connection_credential_outcome_unknown_result(
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpSecretCommandResult:
    record = reservation.record
    return LocalHttpSecretCommandResult(
        command_name=DEFAULT_CONNECTION_CREDENTIAL_CONFIGURE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="outcome_unknown",
        result_reason="default connection credential outcome is unknown.",
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=(record.failure_category if record is not None else None),
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        secret=None,
        onboarding=None,
        default_credential=None,
    )


def _fail_idempotency(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    failure_category: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord | None:
    try:
        return fail_command_idempotency(
            expected_history=expected_history,
            storage_provider=storage_provider,
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            failure_category=failure_category,
            failure_reason=COMMAND_FAILURE_REASON,
            now=timestamp_string(clock()),
        )
    except CommandIdempotencyCommandError:
        return None


def _complete_idempotency(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord:
    return complete_command_idempotency(
        expected_history=expected_history,
        storage_provider=storage_provider,
        expected_reservation=expected_reservation,
        scope=scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=None,
        trace_event_id=None,
        trace_event_sequence=None,
        now=timestamp_string(clock()),
    )


def _duplicate_or_conflict_result(
    *,
    command_name: str,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpSecretCommandResult:
    record = reservation.record
    result_state = (
        "idempotency_conflict"
        if reservation.state is CommandIdempotencyReservationState.CONFLICT
        else reservation.state.value
    )
    return LocalHttpSecretCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state=result_state,
        result_reason=reservation.reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=record.failure_category if record is not None else None,
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        secret=None,
        onboarding=None,
    )


def _completed_result(
    *,
    command_name: str,
    reservation: CommandIdempotencyReservationResult,
    record: CommandIdempotencyRecord,
    secret: SecretCommandResult | None,
    onboarding: ConnectionOnboardingResult | None,
    result_reason: str,
    default_credential: DefaultConnectionCredentialConfigureResult | None = None,
) -> LocalHttpSecretCommandResult:
    return LocalHttpSecretCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="completed",
        result_reason=result_reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value,
        idempotency_failure_category=record.failure_category,
        idempotency_failure_reason=record.failure_reason,
        secret=secret,
        onboarding=onboarding,
        default_credential=default_credential,
    )
