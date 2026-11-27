"""SQLite projection store for ADR-123 run-delegated computer operations."""

from __future__ import annotations

import re
import sqlite3
from uuid import RFC_4122, UUID

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    create_intent_sequential_run_computer_operation,
    terminalize_sequential_run_computer_operation,
    validate_sequential_run_computer_operation_record_payload,
    validate_sequential_run_computer_terminal_operation,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionCompareAndSetError,
    SequentialRunComputerExecutionPersistenceError,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_TABLE = "agent_run_sequential_computer_operations"
_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"
_COLUMNS = (
    "schema_id",
    "schema_version",
    "operation_id",
    "invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "move_sequence",
    "delegation_id",
    "delegation_scope_digest",
    "allowance_ordinal",
    "physical_resource_lock_id",
    "binding_digest",
    "policy_digest",
    "limits_digest",
    "plan_commitment",
    "operation_request_commitment",
    "state",
    "intent_event_id",
    "terminal_event_id",
    "provider_outcome",
    "created_at",
    "updated_at",
)
_COLUMNS_SQL = ",\n                ".join(_COLUMNS)


class SQLiteSequentialRunComputerExecutionStore:
    """Persist only content-free operation projections inside an outer UoW."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork | None = None,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def create_intent_operation(
        self,
        *,
        scope: TransactionScope,
        operation: SequentialRunComputerOperationRecord,
    ) -> SequentialRunComputerOperationRecord:
        self._require_write_scope(scope)
        exact = _revalidate_operation(operation)
        if exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
            raise SequentialRunComputerExecutionPersistenceError(
                "only an intent-recorded run-delegated operation can be created."
            )
        intent = self._intent_for_event(exact.payload["intent_event_id"])
        try:
            derived = create_intent_sequential_run_computer_operation(
                intent=intent,
                intent_event_id=exact.payload["intent_event_id"],
            )
        except SequentialRunComputerExecutionValidationError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated operation does not match its canonical intent."
            ) from exc
        if derived != exact:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated operation does not match its canonical intent."
            )

        reservation = self._reservation_for(exact.payload["physical_resource_lock_id"])
        if reservation is not None:
            raise self._reservation_conflict(exact, reservation)

        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"""
                    INSERT INTO {_TABLE} ({_COLUMNS_SQL})
                    VALUES ({", ".join("?" for _ in _COLUMNS)})
                    RETURNING {_COLUMNS_SQL}
                    """,
                    _record_values(exact),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            reservation = self._reservation_for(exact.payload["physical_resource_lock_id"])
            if reservation is not None:
                raise self._reservation_conflict(exact, reservation) from exc
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated intent operation could not be persisted exactly."
            ) from exc
        persisted = _record_from_required_row(row)
        if persisted != exact:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated intent operation RETURNING readback did not match."
            )
        readback = self._require_fresh_readback(exact)
        if not _reservation_matches(
            self._reservation_for(exact.payload["physical_resource_lock_id"]),
            exact,
        ):
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer T1 reservation readback did not match."
            )
        return readback

    def get_operation(
        self,
        operation_id: str,
    ) -> SequentialRunComputerOperationRecord | None:
        exact_id = _require_uuid("operation_id", operation_id)
        try:
            row = self._connection.execute(
                f"""
                SELECT {_COLUMNS_SQL}
                FROM {_TABLE}
                WHERE operation_id = ?
                """,
                (exact_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer operation could not be read."
            ) from exc
        return None if row is None else _record_from_row(row)

    def read_operations_for_run(
        self, *, run_id: str, limit: int, after_operation_id: str | None = None
    ) -> tuple[SequentialRunComputerOperationRecord, ...]:
        run_id = _require_uuid("run_id", run_id)
        after = (
            "" if after_operation_id is None else _require_uuid("operation_id", after_operation_id)
        )
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("computer operation page limit is invalid.")
        try:
            rows = self._connection.execute(
                f"SELECT {_COLUMNS_SQL} FROM {_TABLE} WHERE run_id = ? "
                "AND operation_id COLLATE BINARY > ? ORDER BY operation_id COLLATE BINARY LIMIT ?",
                (run_id, after, limit),
            ).fetchall()
        except sqlite3.Error as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer operations could not be read."
            ) from exc
        return tuple(_record_from_row(row) for row in rows)

    def get_physical_resource_reservation(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionPhysicalResourceReservation | None:
        exact_lock_id = _require_sha256(
            "physical_resource_lock_id",
            physical_resource_lock_id,
        )
        try:
            row = self._connection.execute(
                f"""
                SELECT physical_resource_lock_id, operation_schema_id,
                       operation_id, reserved_at
                FROM {_RESERVATION_TABLE}
                WHERE physical_resource_lock_id = ?
                """,
                (exact_lock_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "common computer physical reservation could not be read."
            ) from exc
        if row is None:
            return None
        try:
            return ComputerExecutionPhysicalResourceReservation(
                physical_resource_lock_id=row["physical_resource_lock_id"],
                operation_schema_id=row["operation_schema_id"],
                operation_id=row["operation_id"],
                reserved_at=row["reserved_at"],
            )
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "durable common computer physical reservation is invalid."
            ) from exc

    def terminalize_operation(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialRunComputerOperationRecord,
        replacement: SequentialRunComputerOperationRecord,
    ) -> SequentialRunComputerOperationRecord:
        self._require_write_scope(scope)
        exact_expected = _revalidate_operation(expected)
        exact_replacement = _revalidate_operation(replacement)
        terminal_event_id = exact_replacement.payload["terminal_event_id"]
        if type(terminal_event_id) is not str:
            raise SequentialRunComputerExecutionPersistenceError(
                "terminal operation requires a terminal event."
            )
        terminal = self._terminal_for_event(terminal_event_id)
        try:
            derived = terminalize_sequential_run_computer_operation(
                exact_expected,
                terminal=terminal,
                terminal_event_id=terminal_event_id,
            )
            validate_sequential_run_computer_terminal_operation(
                terminal,
                operation=exact_replacement,
                terminal_event_id=terminal_event_id,
            )
        except SequentialRunComputerExecutionValidationError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated terminal operation is not the exact next state."
            ) from exc
        if derived != exact_replacement:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated terminal operation is not the exact next state."
            )
        current = self.get_operation(exact_expected.operation_id)
        if current != exact_expected:
            raise SequentialRunComputerExecutionCompareAndSetError(
                "run-delegated computer operation is no longer current."
            )
        reservation = self._reservation_for(exact_expected.payload["physical_resource_lock_id"])
        if not _reservation_matches(reservation, exact_expected):
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer operation lacks its exact physical reservation."
            )

        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"""
                    UPDATE {_TABLE}
                    SET state = ?,
                        terminal_event_id = ?,
                        provider_outcome = ?,
                        updated_at = ?
                    WHERE operation_id = ?
                      AND state = ?
                      AND intent_event_id = ?
                      AND updated_at = ?
                    RETURNING {_COLUMNS_SQL}
                    """,
                    (
                        exact_replacement.state.value,
                        terminal_event_id,
                        exact_replacement.provider_outcome,
                        exact_replacement.payload["updated_at"],
                        exact_expected.operation_id,
                        exact_expected.state.value,
                        exact_expected.payload["intent_event_id"],
                        exact_expected.payload["updated_at"],
                    ),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated terminal operation was rejected."
            ) from exc
        if row is None:
            raise SequentialRunComputerExecutionCompareAndSetError(
                "run-delegated computer operation is no longer current."
            )
        persisted = _record_from_required_row(row)
        if persisted != exact_replacement:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated terminal operation RETURNING readback did not match."
            )
        if self._reservation_for(exact_expected.payload["physical_resource_lock_id"]):
            raise SequentialRunComputerExecutionPersistenceError(
                "terminal operation did not release its physical reservation."
            )
        return self._require_fresh_readback(exact_replacement)

    def _intent_for_event(self, event_id: str) -> SequentialRunComputerExecutionIntent:
        payload = self._event_payload(
            event_id,
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
        )
        try:
            return SequentialRunComputerExecutionIntent(payload)
        except SequentialRunComputerExecutionValidationError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "canonical run-delegated computer intent is invalid."
            ) from exc

    def _terminal_for_event(
        self,
        event_id: str,
    ) -> SequentialRunComputerExecutionTerminal:
        payload = self._event_payload(
            event_id,
            event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
        )
        try:
            return SequentialRunComputerExecutionTerminal(payload)
        except SequentialRunComputerExecutionValidationError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "canonical run-delegated computer terminal is invalid."
            ) from exc

    def _event_payload(self, event_id: str, *, event_type: str) -> object:
        exact_id = _require_uuid("event_id", event_id)
        try:
            row = self._connection.execute(
                """
                SELECT event_type, source, payload_json
                FROM events
                WHERE id = ?
                """,
                (exact_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "canonical run-delegated computer event could not be read."
            ) from exc
        if (
            row is None
            or row["event_type"] != event_type
            or row["source"] != SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
        ):
            raise SequentialRunComputerExecutionPersistenceError(
                "canonical run-delegated computer event identity is invalid."
            )
        try:
            return decode_json(row["payload_json"])
        except JsonCodecError as exc:
            raise SequentialRunComputerExecutionPersistenceError(
                "canonical run-delegated computer event payload is invalid."
            ) from exc

    def _reservation_for(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionPhysicalResourceReservation | None:
        return self.get_physical_resource_reservation(physical_resource_lock_id)

    def _reservation_conflict(
        self,
        operation: SequentialRunComputerOperationRecord,
        reservation: ComputerExecutionPhysicalResourceReservation,
    ) -> SequentialRunComputerExecutionPersistenceError:
        if _reservation_matches(reservation, operation):
            return SequentialRunComputerExecutionPersistenceError(
                "run-delegated intent operation already exists."
            )
        return SequentialRunComputerExecutionResourceLockedError(
            "physical computer resource already has an unresolved operation."
        )

    def _require_fresh_readback(
        self,
        expected: SequentialRunComputerOperationRecord,
    ) -> SequentialRunComputerOperationRecord:
        readback = self.get_operation(expected.operation_id)
        if readback != expected:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer operation fresh readback did not match."
            )
        return readback

    def _require_write_scope(self, scope: TransactionScope) -> None:
        if self._transactions is None:
            raise SequentialRunComputerExecutionPersistenceError(
                "run-delegated computer operation store is not configured for writes."
            )
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )


def _record_values(record: SequentialRunComputerOperationRecord) -> tuple[object, ...]:
    payload = record.payload
    return tuple(
        payload[column].value
        if column == "state" and isinstance(payload[column], SequentialRunComputerOperationState)
        else payload[column]
        for column in _COLUMNS
    )


def _record_from_required_row(row: sqlite3.Row | None) -> SequentialRunComputerOperationRecord:
    if row is None:
        raise SequentialRunComputerExecutionPersistenceError(
            "run-delegated computer operation write returned no record."
        )
    return _record_from_row(row)


def _record_from_row(row: sqlite3.Row) -> SequentialRunComputerOperationRecord:
    try:
        return SequentialRunComputerOperationRecord({column: row[column] for column in _COLUMNS})
    except (
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        SequentialRunComputerExecutionValidationError,
    ) as exc:
        raise SequentialRunComputerExecutionPersistenceError(
            "durable run-delegated computer operation is invalid."
        ) from exc


def _revalidate_operation(value: object) -> SequentialRunComputerOperationRecord:
    if type(value) is not SequentialRunComputerOperationRecord:
        raise SequentialRunComputerExecutionPersistenceError(
            "run-delegated computer operation is not an exact domain value."
        )
    try:
        payload = validate_sequential_run_computer_operation_record_payload(value.payload)
        snapshot = SequentialRunComputerOperationRecord(payload)
    except SequentialRunComputerExecutionValidationError as exc:
        raise SequentialRunComputerExecutionPersistenceError(
            "run-delegated computer operation is invalid."
        ) from exc
    if snapshot != value:
        raise SequentialRunComputerExecutionPersistenceError(
            "run-delegated computer operation failed exact revalidation."
        )
    return value


def _reservation_matches(
    reservation: ComputerExecutionPhysicalResourceReservation | None,
    operation: SequentialRunComputerOperationRecord,
) -> bool:
    return (
        reservation is not None
        and reservation.physical_resource_lock_id == operation.payload["physical_resource_lock_id"]
        and reservation.operation_schema_id == SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID
        and reservation.operation_id == operation.operation_id
        and reservation.reserved_at == operation.payload["created_at"]
    )


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialRunComputerExecutionPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialRunComputerExecutionPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialRunComputerExecutionPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or re.fullmatch(
            r"sha256:[0-9a-f]{64}",
            value,
            flags=re.ASCII,
        )
        is None
    ):
        raise SequentialRunComputerExecutionPersistenceError(
            f"{field_name} must be one canonical SHA-256 digest."
        )
    return value
