from __future__ import annotations

import sqlite3
from types import MappingProxyType

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
    receipt_values,
)
from branespace.data_layer.common.transactions.canonical_commands.command_receipts import (
    command_receipt_write,
    expiry_already_checked,
)
from branespace.data_layer.common.transactions.canonical_commands.receipt_values import (
    _canonical_timestamp,
    _column_record,
    _duplicate_reservation_state,
    _normalize_optional_text,
    _optional_to_db,
    _scope_key,
    _trace_pair_values,
    _validate_expected_reservation,
    _validate_scope,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    validate_failure_category,
    validate_failure_reason,
    validate_idempotency_key,
)

_RECEIPT_OPERATIONS = MappingProxyType(
    {
        # SQLite runs BEFORE INSERT triggers even when ON CONFLICT skips the row.
        "reserve": """
        INSERT INTO command_idempotency (
            command_name,
            command_origin,
            authority_scope,
            profile_namespace,
            caller_plugin_id,
            capability_name,
            requested_provider_id,
            idempotency_key,
            request_digest,
            state,
            selected_provider_id,
            invocation_id,
            trace_event_id,
            trace_event_sequence,
            failure_category,
            failure_reason,
            created_at,
            updated_at,
            expires_at
        )
        SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        WHERE NOT EXISTS (
            SELECT 1 FROM command_idempotency
            WHERE (command_name, command_origin, authority_scope, profile_namespace,
                   caller_plugin_id, capability_name, requested_provider_id, idempotency_key)
                = (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)
        )
        ON CONFLICT (
            command_name, command_origin, authority_scope, profile_namespace,
            caller_plugin_id, capability_name, requested_provider_id, idempotency_key
        ) DO NOTHING
        RETURNING *
        """,
        "complete": """
        UPDATE command_idempotency
        SET state = ?,
            selected_provider_id = ?,
            invocation_id = ?,
            trace_event_id = ?,
            trace_event_sequence = ?,
            failure_category = '',
            failure_reason = '',
            updated_at = ?
        WHERE command_name = ?
            AND command_origin = ?
            AND authority_scope = ?
            AND profile_namespace = ?
            AND caller_plugin_id = ?
            AND capability_name = ?
            AND requested_provider_id = ?
            AND idempotency_key = ?
            AND state = ?
            AND request_digest = ?
            AND selected_provider_id = ?
            AND invocation_id = ?
            AND trace_event_id = ''
            AND trace_event_sequence IS NULL
            AND failure_category = ''
            AND failure_reason = ''
            AND created_at = ?
            AND updated_at = ?
            AND expires_at = ?
        RETURNING
            command_name,
            command_origin,
            authority_scope,
            profile_namespace,
            caller_plugin_id,
            capability_name,
            requested_provider_id,
            idempotency_key,
            request_digest,
            state,
            selected_provider_id,
            invocation_id,
            trace_event_id,
            trace_event_sequence,
            failure_category,
            failure_reason,
            created_at,
            updated_at,
            expires_at
        """,
        "fail": """
        UPDATE command_idempotency
        SET state = ?,
            selected_provider_id = ?,
            invocation_id = ?,
            trace_event_id = ?,
            trace_event_sequence = ?,
            failure_category = ?,
            failure_reason = ?,
            updated_at = ?
        WHERE command_name = ?
            AND command_origin = ?
            AND authority_scope = ?
            AND profile_namespace = ?
            AND caller_plugin_id = ?
            AND capability_name = ?
            AND requested_provider_id = ?
            AND idempotency_key = ?
            AND state = ?
            AND request_digest = ?
            AND selected_provider_id = ?
            AND invocation_id = ?
            AND trace_event_id = ''
            AND trace_event_sequence IS NULL
            AND failure_category = ''
            AND failure_reason = ''
            AND created_at = ?
            AND updated_at = ?
            AND expires_at = ?
        RETURNING
            command_name,
            command_origin,
            authority_scope,
            profile_namespace,
            caller_plugin_id,
            capability_name,
            requested_provider_id,
            idempotency_key,
            request_digest,
            state,
            selected_provider_id,
            invocation_id,
            trace_event_id,
            trace_event_sequence,
            failure_category,
            failure_reason,
            created_at,
            updated_at,
            expires_at
        """,
        "prune": """
        DELETE FROM command_idempotency
        WHERE expires_at <= ?
        """,
    }
)


class SQLiteCommandIdempotencyRegistry:
    def __init__(self, connection: sqlite3.Connection, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions

    def _write(self, operation, parameters):
        statement = _RECEIPT_OPERATIONS[operation]
        scope = None if self._transactions is None else self._transactions._scope
        original = command_implementations_current(_RECEIPT_IMPLEMENTATIONS, participants=(self,))
        if original and operation == "prune" and expiry_already_checked(self, parameters[0]):
            return None
        with command_receipt_write(
            self, scope, original=original, counts_all_changes=True
        ) as changed_other_tables:
            before = self._connection.total_changes if scope is not None and original else None
            cursor = self._connection.execute(statement, parameters)
            try:
                result = cursor.fetchone() if cursor.description is not None else None
                # Each affected receipt row also advances the bundled change clock once.
                # A different trigger invalidates every retained dependency in this writer.
                if (
                    before is not None
                    and self._connection.total_changes - before != 2 * cursor.rowcount
                ):
                    changed_other_tables()
                return result
            finally:
                cursor.close()

    def reserve(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        request_digest: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        now: str,
        expires_at: str,
    ) -> CommandIdempotencyReservationResult:
        normalized_now, now_value = _canonical_timestamp("now", now)
        normalized_expires_at, expires_at_value = _canonical_timestamp(
            "expires_at",
            expires_at,
        )
        if expires_at_value <= now_value:
            raise CommandIdempotencyValidationError(
                "expires_at must be later than now for a reservation."
            )
        record = CommandIdempotencyRecord(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            state=CommandIdempotencyRecordState.IN_PROGRESS,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=None,
            trace_event_sequence=None,
            failure_category=None,
            failure_reason=None,
            created_at=normalized_now,
            updated_at=normalized_now,
            expires_at=normalized_expires_at,
        )
        self._prune_expired(now=record.updated_at)
        stored = self._write(
            "reserve",
            (
                record.scope.command_name,
                record.scope.command_origin,
                record.scope.authority_scope,
                _optional_to_db(record.scope.profile_namespace),
                _optional_to_db(record.scope.caller_plugin_id),
                _optional_to_db(record.scope.capability_name),
                _optional_to_db(record.scope.requested_provider_id),
                record.idempotency_key,
                record.request_digest,
                record.state.value,
                _optional_to_db(record.selected_provider_id),
                _optional_to_db(record.invocation_id),
                "",
                None,
                "",
                "",
                record.created_at,
                record.updated_at,
                record.expires_at,
            ),
        )
        if stored is None:
            existing = self.get(scope=record.scope, idempotency_key=record.idempotency_key)
            if existing is None:
                raise CommandIdempotencyValidationError("command idempotency record not found.")
            if existing.request_digest != record.request_digest:
                return CommandIdempotencyReservationResult(
                    state=CommandIdempotencyReservationState.CONFLICT,
                    record=existing,
                    reason="idempotency key reused for different request.",
                )
            return CommandIdempotencyReservationResult(
                state=_duplicate_reservation_state(existing.state),
                record=existing,
                reason="idempotency key already has matching request.",
            )

        persisted = _record_from_row(stored)
        return CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.RESERVED,
            record=persisted,
            reason="idempotency key reserved.",
        )

    def complete(
        self,
        *,
        expected_reservation: CommandIdempotencyRecord,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        trace_event_id: str | None,
        trace_event_sequence: int | None,
        now: str,
    ) -> CommandIdempotencyRecord:
        normalized_now, _ = _canonical_timestamp("now", now)
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        expected = _validate_expected_reservation(
            expected_reservation,
            scope=normalized_scope,
            idempotency_key=normalized_key,
        )
        normalized_trace_event_id, normalized_trace_event_sequence = _trace_pair_values(
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
        )
        row = self._write(
            "complete",
            (
                CommandIdempotencyRecordState.COMPLETED.value,
                _normalize_optional_text("selected_provider_id", selected_provider_id),
                _normalize_optional_text("invocation_id", invocation_id),
                normalized_trace_event_id,
                normalized_trace_event_sequence,
                normalized_now,
                *_scope_key(normalized_scope),
                normalized_key,
                CommandIdempotencyRecordState.IN_PROGRESS.value,
                expected.request_digest,
                _optional_to_db(expected.selected_provider_id),
                _optional_to_db(expected.invocation_id),
                expected.created_at,
                expected.updated_at,
                expected.expires_at,
            ),
        )
        if row is None:
            raise CommandIdempotencyValidationError(
                "command idempotency reservation is no longer current."
            )
        return _record_from_row(row)

    def fail(
        self,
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
    ) -> CommandIdempotencyRecord:
        normalized_now, _ = _canonical_timestamp("now", now)
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        expected = _validate_expected_reservation(
            expected_reservation,
            scope=normalized_scope,
            idempotency_key=normalized_key,
        )
        normalized_trace_event_id, normalized_trace_event_sequence = _trace_pair_values(
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
        )
        row = self._write(
            "fail",
            (
                CommandIdempotencyRecordState.FAILED.value,
                _normalize_optional_text("selected_provider_id", selected_provider_id),
                _normalize_optional_text("invocation_id", invocation_id),
                normalized_trace_event_id,
                normalized_trace_event_sequence,
                validate_failure_category(failure_category),
                validate_failure_reason(failure_reason),
                normalized_now,
                *_scope_key(normalized_scope),
                normalized_key,
                CommandIdempotencyRecordState.IN_PROGRESS.value,
                expected.request_digest,
                _optional_to_db(expected.selected_provider_id),
                _optional_to_db(expected.invocation_id),
                expected.created_at,
                expected.updated_at,
                expected.expires_at,
            ),
        )
        if row is None:
            raise CommandIdempotencyValidationError(
                "command idempotency reservation is no longer current."
            )
        return _record_from_row(row)

    def get(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
    ) -> CommandIdempotencyRecord | None:
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        row = self._connection.execute(
            """
            SELECT
                command_name,
                command_origin,
                authority_scope,
                profile_namespace,
                caller_plugin_id,
                capability_name,
                requested_provider_id,
                idempotency_key,
                request_digest,
                state,
                selected_provider_id,
                invocation_id,
                trace_event_id,
                trace_event_sequence,
                failure_category,
                failure_reason,
                created_at,
                updated_at,
                expires_at
            FROM command_idempotency
            WHERE command_name = ?
                AND command_origin = ?
                AND authority_scope = ?
                AND profile_namespace = ?
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (*_scope_key(normalized_scope), normalized_key),
        ).fetchone()
        return None if row is None else _record_from_row(row)

    def _record_by_key(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
    ) -> CommandIdempotencyRecord:
        record = self.get(scope=scope, idempotency_key=idempotency_key)
        if record is None:
            raise CommandIdempotencyValidationError("command idempotency record not found.")
        return record

    def _prune_expired(self, *, now: str) -> None:
        normalized_now, _ = _canonical_timestamp("now", now)
        self._write(
            "prune",
            (normalized_now,),
        )


def _record_from_row(row: sqlite3.Row) -> CommandIdempotencyRecord:
    return _column_record(row)


_RECEIPT_IMPLEMENTATIONS = capture_command_implementations(globals(), vars(receipt_values))
