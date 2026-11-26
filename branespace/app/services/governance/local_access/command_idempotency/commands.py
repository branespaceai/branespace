from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)


class CommandIdempotencyCommandError(RuntimeError):
    """Raised when a command idempotency reservation cannot be attempted."""


class CommandIdempotencyOutcomeUnknown(CommandIdempotencyCommandError):
    """A receipt mutation may have committed; the command must not be retried."""


@contextmanager
def _registry_owner(provider, *, readonly, expected_history):
    from branespace.app.runtime.storage.managed_history import has_native_phase_reader

    if has_native_phase_reader(provider) and (
        expected_history is not None
        or provider.expected_history is not None
        or provider.expected_revision is not None
        or getattr(provider, "expected_identity", None) is not None
    ):
        # A deferred visit needs a captured identity. An unpinned provider's
        # ordinary session discovers it before the receipt operation.
        with provider.phase_session(readonly=readonly, expected_history=expected_history) as owner:
            yield owner, True
    else:
        with provider.session(readonly=readonly) as session:
            yield session, False


def _with_registry[T](
    *,
    operation: str,
    callback: Callable[[CommandIdempotencyRegistry], T],
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
    reservation_time: str | None = None,
) -> T:
    if storage_provider is None:
        raise TypeError("command receipts require a storage provider.")
    committed = False
    try:
        readonly = operation == "read"
        with _registry_owner(
            storage_provider, readonly=readonly, expected_history=expected_history
        ) as opened_owner:
            owner, deferred = opened_owner
            if readonly:
                with owner.admitted_read() if deferred else owner.read_snapshot() as opened:
                    session = opened[0] if deferred else owner
                    if expected_history is not None:
                        session.history.require_current(expected_history)
                    result = callback(session.idempotency)
            else:
                if (
                    deferred
                    and reservation_time is not None
                    and hasattr(type(owner), "command_reservation")
                ):
                    boundary = owner.command_reservation(reservation_time)
                elif deferred and hasattr(type(owner), "admitted_transaction"):
                    boundary = owner.admitted_transaction()
                else:
                    boundary = owner.transaction()
                with boundary as opened:
                    session, scope = opened[:2] if deferred else (owner, opened)
                    if expected_history is not None:
                        session.history.require_current(expected_history, scope=scope)
                    result = callback(session.idempotency)
                committed = True
        receipt = getattr(session, "_fact_cleanup_receipt", None) if deferred else None
        if receipt is not None and receipt.confirmed is not True:
            raise ConversationStorageError("Command receipt cleanup is unconfirmed.")
        return result
    except TransactionOutcomeUnknownError as exc:
        raise CommandIdempotencyOutcomeUnknown(
            "Command idempotency outcome is unknown; inspect before another command."
        ) from exc
    except (
        ConversationStorageError,
        CoreStorageUnavailable,
        CommandIdempotencyValidationError,
        TransactionError,
    ) as exc:
        if committed:
            raise CommandIdempotencyOutcomeUnknown(
                "Command idempotency acknowledgement is unavailable; inspect before another command."
            ) from exc
        raise CommandIdempotencyCommandError(
            "Command idempotency persistence is unavailable."
        ) from exc


def reserve_command_idempotency(
    *,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    request_digest: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    now: str,
    expires_at: str,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> CommandIdempotencyReservationResult:
    return _with_registry(
        storage_provider=storage_provider,
        expected_history=expected_history,
        operation="reservation",
        reservation_time=now,
        callback=lambda registry: registry.reserve(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            now=now,
            expires_at=expires_at,
        ),
    )


def read_command_idempotency(
    *,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> CommandIdempotencyRecord | None:
    return _with_registry(
        storage_provider=storage_provider,
        expected_history=expected_history,
        operation="read",
        callback=lambda registry: registry.get(
            scope=scope,
            idempotency_key=idempotency_key,
        ),
    )


def complete_command_idempotency(
    *,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
    now: str,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> CommandIdempotencyRecord:
    return _with_registry(
        storage_provider=storage_provider,
        expected_history=expected_history,
        operation="completion",
        callback=lambda registry: registry.complete(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            now=now,
        ),
    )


def fail_command_idempotency(
    *,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
    failure_category: str,
    failure_reason: str,
    now: str,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
) -> CommandIdempotencyRecord:
    return _with_registry(
        storage_provider=storage_provider,
        expected_history=expected_history,
        operation="failure",
        callback=lambda registry: registry.fail(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            failure_category=failure_category,
            failure_reason=failure_reason,
            now=now,
        ),
    )
