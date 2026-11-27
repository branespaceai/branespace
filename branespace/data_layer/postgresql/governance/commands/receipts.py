"""Scoped command receipts participating in a PostgreSQL unit of work."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

from psycopg import Connection

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.canonical_commands.command_receipts import (
    command_receipt_write,
    expiry_already_checked,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    require_non_empty,
    validate_failure_category,
    validate_failure_reason,
    validate_idempotency_key,
)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


_RECEIPT_OPERATIONS = MappingProxyType(
    {
        "prune": "DELETE FROM command_idempotency WHERE expires_at <= %s",
        "reserve": """
        INSERT INTO command_idempotency (
            command_name, command_origin, authority_scope, profile_namespace,
            caller_plugin_id, capability_name, requested_provider_id,
            idempotency_key, request_digest, state, selected_provider_id,
            invocation_id, trace_event_id, trace_event_sequence,
            failure_category, failure_reason, created_at, updated_at, expires_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (
            command_name, command_origin, authority_scope, profile_namespace,
            caller_plugin_id, capability_name, requested_provider_id, idempotency_key
        ) DO NOTHING
        RETURNING *
        """,
        "finish": """
        UPDATE command_idempotency
        SET state = %s,
            selected_provider_id = %s,
            invocation_id = %s,
            trace_event_id = %s,
            trace_event_sequence = %s,
            failure_category = %s,
            failure_reason = %s,
            updated_at = %s
        WHERE command_name = %s
            AND command_origin = %s
            AND authority_scope = %s
            AND profile_namespace = %s
            AND caller_plugin_id = %s
            AND capability_name = %s
            AND requested_provider_id = %s
            AND idempotency_key = %s
            AND state = %s
            AND request_digest = %s
            AND selected_provider_id = %s
            AND invocation_id = %s
            AND trace_event_id = ''
            AND trace_event_sequence IS NULL
            AND failure_category = ''
            AND failure_reason = ''
            AND created_at = %s
            AND updated_at = %s
            AND expires_at = %s
        RETURNING *
        """,
    }
)


class PostgreSQLCommandIdempotencyRegistry:
    def __init__(self, connection: Connection, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def _write(self, operation, parameters):
        statement = _RECEIPT_OPERATIONS[operation]
        scope = None if self._transactions is None else self._transactions._scope
        original = command_implementations_current(_RECEIPT_IMPLEMENTATIONS, participants=(self,))
        if original and operation == "prune" and expiry_already_checked(self, parameters[0]):
            return None
        with command_receipt_write(self, scope, original=original):
            cursor = self._connection.execute(statement, parameters)
            try:
                return cursor.fetchone() if cursor.description is not None else None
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
        self._transactions.require_writable(self._connection)
        normalized_now, now_value = _canonical_timestamp("now", now)
        normalized_expires_at, expires_at_value = _canonical_timestamp("expires_at", expires_at)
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
        self._write("prune", (normalized_now,))
        row = self._write(
            "reserve",
            (
                *_scope_key(record.scope),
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
        if row is not None:
            return CommandIdempotencyReservationResult(
                state=CommandIdempotencyReservationState.RESERVED,
                record=_record_from_row(row),
                reason="idempotency key reserved.",
            )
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
        return self._finish(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            state=CommandIdempotencyRecordState.COMPLETED,
            failure_category=None,
            failure_reason=None,
            now=now,
        )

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
        return self._finish(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            state=CommandIdempotencyRecordState.FAILED,
            failure_category=failure_category,
            failure_reason=failure_reason,
            now=now,
        )

    def _finish(
        self,
        *,
        expected_reservation: CommandIdempotencyRecord,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        trace_event_id: str | None,
        trace_event_sequence: int | None,
        state: CommandIdempotencyRecordState,
        failure_category: str | None,
        failure_reason: str | None,
        now: str,
    ) -> CommandIdempotencyRecord:
        self._transactions.require_writable(self._connection)
        normalized_now, _ = _canonical_timestamp("now", now)
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        expected = _validate_expected_reservation(
            expected_reservation, scope=normalized_scope, idempotency_key=normalized_key
        )
        normalized_trace_event_id, normalized_trace_event_sequence = _trace_pair_values(
            trace_event_id=trace_event_id, trace_event_sequence=trace_event_sequence
        )
        row = self._write(
            "finish",
            (
                state.value,
                _normalize_optional_text("selected_provider_id", selected_provider_id),
                _normalize_optional_text("invocation_id", invocation_id),
                normalized_trace_event_id,
                normalized_trace_event_sequence,
                validate_failure_category(failure_category)
                if state is CommandIdempotencyRecordState.FAILED
                else "",
                validate_failure_reason(failure_reason)
                if state is CommandIdempotencyRecordState.FAILED
                else "",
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
            SELECT * FROM command_idempotency
            WHERE command_name = %s
                AND command_origin = %s
                AND authority_scope = %s
                AND profile_namespace = %s
                AND caller_plugin_id = %s
                AND capability_name = %s
                AND requested_provider_id = %s
                AND idempotency_key = %s
            """,
            (*_scope_key(normalized_scope), normalized_key),
        ).fetchone()
        return None if row is None else _record_from_row(row)


def _record_from_row(row: Mapping[str, Any]) -> CommandIdempotencyRecord:
    scope = CommandIdempotencyScope(
        command_name=row["command_name"],
        command_origin=row["command_origin"],
        authority_scope=row["authority_scope"],
        profile_namespace=_optional_from_db(row["profile_namespace"]),
        caller_plugin_id=_optional_from_db(row["caller_plugin_id"]),
        capability_name=_optional_from_db(row["capability_name"]),
        requested_provider_id=_optional_from_db(row["requested_provider_id"]),
    )
    return CommandIdempotencyRecord(
        scope=scope,
        idempotency_key=row["idempotency_key"],
        request_digest=row["request_digest"],
        state=row["state"],
        selected_provider_id=_optional_from_db(row["selected_provider_id"]),
        invocation_id=_optional_from_db(row["invocation_id"]),
        trace_event_id=_optional_from_db(row["trace_event_id"]),
        trace_event_sequence=row["trace_event_sequence"],
        failure_category=_optional_from_db(row["failure_category"]),
        failure_reason=_optional_from_db(row["failure_reason"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
    )


def _canonical_timestamp(field_name: str, value: str) -> tuple[str, datetime]:
    normalized = require_non_empty(field_name, value)
    try:
        parsed = datetime.strptime(normalized, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != normalized:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        )
    return normalized, parsed


def _validate_scope(scope: CommandIdempotencyScope) -> CommandIdempotencyScope:
    if not isinstance(scope, CommandIdempotencyScope):
        raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
    return scope


def _validate_expected_reservation(
    expected_reservation: CommandIdempotencyRecord,
    *,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
) -> CommandIdempotencyRecord:
    if (
        type(expected_reservation) is not CommandIdempotencyRecord
        or expected_reservation.scope != scope
        or expected_reservation.idempotency_key != idempotency_key
        or expected_reservation.state is not CommandIdempotencyRecordState.IN_PROGRESS
        or expected_reservation.trace_event_id is not None
        or expected_reservation.trace_event_sequence is not None
        or expected_reservation.failure_category is not None
        or expected_reservation.failure_reason is not None
    ):
        raise CommandIdempotencyValidationError(
            "expected_reservation must be the exact in-progress reservation."
        )
    return expected_reservation


def _scope_key(scope: CommandIdempotencyScope) -> tuple[str, str, str, str, str, str, str]:
    normalized = _validate_scope(scope)
    return (
        normalized.command_name,
        normalized.command_origin,
        normalized.authority_scope,
        _optional_to_db(normalized.profile_namespace),
        _optional_to_db(normalized.caller_plugin_id),
        _optional_to_db(normalized.capability_name),
        _optional_to_db(normalized.requested_provider_id),
    )


def _normalize_optional_text(field_name: str, value: str | None) -> str:
    return "" if value is None else require_non_empty(field_name, value)


def _optional_to_db(value: str | None) -> str:
    return "" if value is None else value


def _optional_from_db(value: str) -> str | None:
    return None if value == "" else value


def _trace_pair_values(
    *, trace_event_id: str | None, trace_event_sequence: int | None
) -> tuple[str, int | None]:
    normalized_trace_event_id = _normalize_optional_text("trace_event_id", trace_event_id)
    if trace_event_sequence is not None and (
        isinstance(trace_event_sequence, bool)
        or not isinstance(trace_event_sequence, int)
        or trace_event_sequence < 1
    ):
        raise CommandIdempotencyValidationError("trace_event_sequence must be a positive int.")
    if (normalized_trace_event_id == "") != (trace_event_sequence is None):
        raise CommandIdempotencyValidationError(
            "trace_event_id and trace_event_sequence must be paired."
        )
    return normalized_trace_event_id, trace_event_sequence


def _duplicate_reservation_state(
    record_state: CommandIdempotencyRecordState,
) -> CommandIdempotencyReservationState:
    if record_state is CommandIdempotencyRecordState.IN_PROGRESS:
        return CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
    if record_state is CommandIdempotencyRecordState.COMPLETED:
        return CommandIdempotencyReservationState.DUPLICATE_COMPLETED
    if record_state is CommandIdempotencyRecordState.FAILED:
        return CommandIdempotencyReservationState.DUPLICATE_FAILED
    raise CommandIdempotencyValidationError("unsupported command idempotency state.")


_RECEIPT_IMPLEMENTATIONS = capture_command_implementations(globals())
