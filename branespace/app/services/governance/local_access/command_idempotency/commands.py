from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionError


class CommandIdempotencyCommandError(RuntimeError):
    """Raised when a command idempotency reservation cannot be attempted."""


def _with_registry[T](
    *,
    home: Path | None,
    operation: str,
    callback: Callable[[SQLiteCommandIdempotencyRegistry], T],
) -> T:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise CommandIdempotencyCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        with closing(connect_existing_database(db_path)) as connection:
            registry = SQLiteCommandIdempotencyRegistry(connection)
            if operation == "read":
                return callback(registry)
            # Receipt mutations share FIFO admission with the commands whose
            # outcomes they record. A returned receipt also requires COMMIT.
            with SQLiteUnitOfWork(connection).transaction():
                return callback(registry)
    except (*DATABASE_OPERATION_ERRORS, CommandIdempotencyValidationError, TransactionError) as exc:
        raise CommandIdempotencyCommandError(
            f"Command idempotency {operation} failed: {exc}"
        ) from exc


def reserve_command_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    request_digest: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    now: str,
    expires_at: str,
) -> CommandIdempotencyReservationResult:
    return _with_registry(
        home=home,
        operation="reservation",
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
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
) -> CommandIdempotencyRecord | None:
    return _with_registry(
        home=home,
        operation="read",
        callback=lambda registry: registry.get(
            scope=scope,
            idempotency_key=idempotency_key,
        ),
    )


def complete_command_idempotency(
    *,
    home: Path | None,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
    now: str,
) -> CommandIdempotencyRecord:
    return _with_registry(
        home=home,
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
    home: Path | None,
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
) -> CommandIdempotencyRecord:
    return _with_registry(
        home=home,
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
