from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.command_idempotency import (
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.connections import (
    CONNECTION_ONBOARD_COMMAND,
    ConnectionCommandError,
    ConnectionOnboardingResult,
    onboard_connection,
)
from branespace.app.services.local_http_setup import (
    IDEMPOTENCY_TTL,
    setup_request_digest,
    timestamp_string,
    utc_now,
)
from branespace.app.services.secrets import (
    SecretCommandError,
    SecretCommandResult,
    delete_secret,
    store_secret,
    update_secret,
)
from branespace.app.services.secrets.commands import (
    SECRET_DELETE_COMMAND,
    SECRET_STORE_COMMAND,
    SECRET_UPDATE_COMMAND,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.secrets import SecretValue
from branespace.kernel.ports.secrets import SecretVault

from .dtos import LocalHttpSecretCommandResult

SECRET_COMMAND_FAILURE_CATEGORY = "secret_command"
CONNECTION_ONBOARDING_FAILURE_CATEGORY = "connection_onboarding"
COMMAND_FAILURE_REASON = "command_failed"


def store_secret_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    secret_value: SecretValue | str,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    payload = {"secret_ref": secret_ref, "secret_value": secret_value}
    return _run_secret_command(
        home=home,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_STORE_COMMAND,
        payload=payload,
        operation=lambda: store_secret(
            home=home,
            secret_ref=secret_ref,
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
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    secret_value: SecretValue | str,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    payload = {"secret_ref": secret_ref, "secret_value": secret_value}
    return _run_secret_command(
        home=home,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_UPDATE_COMMAND,
        payload=payload,
        operation=lambda: update_secret(
            home=home,
            secret_ref=secret_ref,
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
    authority_scope: str,
    idempotency_key: str,
    secret_ref: str,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    payload = {"secret_ref": secret_ref}
    return _run_secret_command(
        home=home,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=SECRET_DELETE_COMMAND,
        payload=payload,
        operation=lambda: delete_secret(
            home=home,
            secret_ref=secret_ref,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def onboard_connection_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_values: Mapping[str, str],
    explicit_secret_refs: Mapping[str, str],
    set_default: bool,
    vault: SecretVault | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpSecretCommandResult:
    payload = {
        "connection_type_id": connection_type_id,
        "display_name": display_name,
        "settings": settings,
        "secret_values": secret_values,
        "explicit_secret_refs": explicit_secret_refs,
        "set_default": set_default,
    }
    return _run_onboarding_command(
        home=home,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        payload=payload,
        operation=lambda: onboard_connection(
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            display_name=display_name,
            settings=settings,
            secret_values=secret_values,
            explicit_secret_refs=explicit_secret_refs,
            set_default=set_default,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
            vault=vault,
        ),
        clock=clock,
    )


def _scope(command_name: str, authority_scope: str) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
    )


def _reserve(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    payload: Mapping[str, Any],
    clock: Callable[[], datetime],
) -> CommandIdempotencyReservationResult:
    request_digest = setup_request_digest(scope=scope, payload=payload)
    now = clock()
    return reserve_command_idempotency(
        home=home,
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
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    command_name: str,
    payload: Mapping[str, Any],
    operation: Callable[[], SecretCommandResult],
    clock: Callable[[], datetime],
) -> LocalHttpSecretCommandResult:
    scope = _scope(command_name, authority_scope)
    reservation = _reserve(
        home=home,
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
        operation_result = operation()
    except SecretCommandError as exc:
        _fail_idempotency(
            home=home,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=SECRET_COMMAND_FAILURE_CATEGORY,
            clock=clock,
        )
        raise SecretCommandError(str(exc)) from None

    completed = _complete_idempotency(
        home=home,
        scope=scope,
        idempotency_key=idempotency_key,
        clock=clock,
    )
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
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    payload: Mapping[str, Any],
    operation: Callable[[], ConnectionOnboardingResult],
    clock: Callable[[], datetime],
) -> LocalHttpSecretCommandResult:
    command_name = CONNECTION_ONBOARD_COMMAND
    scope = _scope(command_name, authority_scope)
    reservation = _reserve(
        home=home,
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
        operation_result = operation()
    except ConnectionCommandError as exc:
        _fail_idempotency(
            home=home,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=CONNECTION_ONBOARDING_FAILURE_CATEGORY,
            clock=clock,
        )
        raise ConnectionCommandError(str(exc)) from None
    except SecretCommandError as exc:
        _fail_idempotency(
            home=home,
            scope=scope,
            idempotency_key=idempotency_key,
            failure_category=CONNECTION_ONBOARDING_FAILURE_CATEGORY,
            clock=clock,
        )
        raise SecretCommandError(str(exc)) from None

    completed = _complete_idempotency(
        home=home,
        scope=scope,
        idempotency_key=idempotency_key,
        clock=clock,
    )
    return _completed_result(
        command_name=command_name,
        reservation=reservation,
        record=completed,
        secret=None,
        onboarding=operation_result,
        result_reason="connection onboarding completed.",
    )


def _fail_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    failure_category: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord:
    return fail_command_idempotency(
        home=home,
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


def _complete_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    clock: Callable[[], datetime],
) -> CommandIdempotencyRecord:
    return complete_command_idempotency(
        home=home,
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
    )
