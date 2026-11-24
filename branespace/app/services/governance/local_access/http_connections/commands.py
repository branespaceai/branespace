from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.governance.connections import (
    CONNECTION_CREATE_COMMAND,
    CONNECTION_DEFAULT_SET_COMMAND,
    CONNECTION_DELETE_COMMAND,
    CONNECTION_DISABLE_COMMAND,
    CONNECTION_UPDATE_COMMAND,
    ConnectionCommandError,
    ConnectionCommandOutcomeUnknown,
    ConnectionCommandResult,
    ConnectionDefaultResult,
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    validate_connection_settings_non_secret_metadata,
)
from branespace.app.services.governance.connections.lifecycle.secret_cleanup import (
    SecretCleanupVault,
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
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from .dtos import LocalHttpConnectionCommandResult

CONNECTION_COMMAND_FAILURE_CATEGORY = "connection_command"
CONNECTION_COMMAND_FAILURE_REASON = "command_failed"


class LocalHttpConnectionOutcomeUnknown(RuntimeError):
    """The reserved operation may have committed, so it cannot be recorded as refused."""


def create_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    settings_payload = _non_secret_settings_payload(settings)
    secret_refs_payload = _secret_refs_payload(secret_refs)
    payload = {
        "connection_type_id": connection_type_id,
        "display_name": display_name,
        "settings": settings_payload,
        "secret_refs": secret_refs_payload,
    }
    return _run_connection_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_CREATE_COMMAND,
        payload=payload,
        operation=lambda: create_connection(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            display_name=display_name,
            settings=settings_payload,
            secret_refs=secret_refs_payload,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def update_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    definition_review: Mapping[str, str] | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    settings_payload = _non_secret_settings_payload(settings)
    secret_refs_payload = _secret_refs_payload(secret_refs)
    payload = {
        "connection_id": connection_id,
        "display_name": display_name,
        "settings": settings_payload,
        "secret_refs": secret_refs_payload,
    }
    if definition_review is not None:
        payload["definition_review"] = dict(definition_review)
    return _run_connection_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_UPDATE_COMMAND,
        payload=payload,
        operation=lambda: update_connection(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_id=connection_id,
            display_name=display_name,
            settings=settings_payload,
            secret_refs=secret_refs_payload,
            definition_review=definition_review,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def disable_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    connection_id: str,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    payload = {"connection_id": connection_id}
    return _run_connection_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_DISABLE_COMMAND,
        payload=payload,
        operation=lambda: disable_connection(
            storage_provider=storage_provider,
            home=home,
            connection_id=connection_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def delete_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    connection_id: str,
    vault: SecretCleanupVault | None = None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    payload = {"connection_id": connection_id}
    return _run_connection_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_DELETE_COMMAND,
        payload=payload,
        operation=lambda: delete_connection(
            storage_provider=storage_provider,
            home=home,
            connection_id=connection_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
            actor_id=actor_id,
        ),
        clock=clock,
    )


def set_global_default_connection_from_local_http(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    connection_type_id: str,
    connection_id: str,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    payload = {
        "connection_type_id": connection_type_id,
        "connection_id": connection_id,
    }
    return _run_connection_command(
        storage_provider=storage_provider,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_DEFAULT_SET_COMMAND,
        payload=payload,
        operation=lambda: set_global_default_connection(
            storage_provider=storage_provider,
            home=home,
            connection_type_id=connection_type_id,
            connection_id=connection_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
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


def _non_secret_settings_payload(settings: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        return validate_connection_settings_non_secret_metadata(settings)
    except ConnectionContractResolutionError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _secret_refs_payload(secret_refs: Mapping[str, str]) -> Mapping[str, str]:
    try:
        return validate_secret_ref_map(secret_refs)
    except ConnectionValidationError as exc:
        raise ConnectionCommandError(str(exc)) from exc


def _run_connection_command(
    *,
    storage_provider: ConversationStorageProvider,
    authority_scope: str,
    idempotency_key: str,
    command_name: str,
    payload: Mapping[str, Any],
    operation: Callable[[], ConnectionCommandResult | ConnectionDefaultResult],
    clock: Callable[[], datetime],
) -> LocalHttpConnectionCommandResult:
    scope = _scope(command_name, authority_scope)
    request_digest = setup_request_digest(scope=scope, payload=payload)
    now = clock()
    reservation = reserve_command_idempotency(
        storage_provider=storage_provider,
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=None,
        invocation_id=None,
        now=timestamp_string(now),
        expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
    )

    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_or_conflict_result(
            command_name=command_name,
            reservation=reservation,
        )

    try:
        operation_result = operation()
    except ConnectionCommandOutcomeUnknown:
        raise LocalHttpConnectionOutcomeUnknown("Connection outcome is unknown.") from None
    except ConnectionCommandError as exc:
        with suppress(CommandIdempotencyCommandError):
            fail_command_idempotency(
                storage_provider=storage_provider,
                expected_reservation=reservation.record,
                scope=scope,
                idempotency_key=idempotency_key,
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category=CONNECTION_COMMAND_FAILURE_CATEGORY,
                failure_reason=CONNECTION_COMMAND_FAILURE_REASON,
                now=timestamp_string(clock()),
            )
        raise ConnectionCommandError(str(exc)) from None

    completed = complete_command_idempotency(
        storage_provider=storage_provider,
        expected_reservation=reservation.record,
        scope=scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=None,
        trace_event_id=None,
        trace_event_sequence=None,
        now=timestamp_string(clock()),
    )
    return _completed_result(
        command_name=command_name,
        reservation=reservation,
        record=completed,
        operation_result=operation_result,
    )


def _duplicate_or_conflict_result(
    *,
    command_name: str,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpConnectionCommandResult:
    record = reservation.record
    result_state = (
        "idempotency_conflict"
        if reservation.state is CommandIdempotencyReservationState.CONFLICT
        else reservation.state.value
    )
    return LocalHttpConnectionCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state=result_state,
        result_reason=reservation.reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=record.failure_category if record is not None else None,
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        connection=None,
        default=None,
    )


def _completed_result(
    *,
    command_name: str,
    reservation: CommandIdempotencyReservationResult,
    record: CommandIdempotencyRecord,
    operation_result: ConnectionCommandResult | ConnectionDefaultResult,
) -> LocalHttpConnectionCommandResult:
    connection = operation_result if isinstance(operation_result, ConnectionCommandResult) else None
    default = operation_result if isinstance(operation_result, ConnectionDefaultResult) else None
    return LocalHttpConnectionCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="completed",
        result_reason="connection command completed.",
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value,
        idempotency_failure_category=record.failure_category,
        idempotency_failure_reason=record.failure_reason,
        connection=connection,
        default=default,
    )
