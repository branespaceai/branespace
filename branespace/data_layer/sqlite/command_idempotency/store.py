from __future__ import annotations

import sqlite3

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    require_non_empty,
    validate_idempotency_key,
)

_UNIQUE_CONSTRAINT_MESSAGE = "UNIQUE constraint failed: command_idempotency."
MAX_FAILURE_CATEGORY_LENGTH = 64
MAX_FAILURE_REASON_LENGTH = 256


class SQLiteCommandIdempotencyRegistry:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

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
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        self._prune_expired(now=record.updated_at)
        try:
            self._connection.execute(
                """
                INSERT INTO command_idempotency (
                    command_name,
                    command_origin,
                    authority_scope,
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
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.scope.command_name,
                    record.scope.command_origin,
                    record.scope.authority_scope,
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
        except sqlite3.IntegrityError as exc:
            if _UNIQUE_CONSTRAINT_MESSAGE not in str(exc):
                raise
            existing = self.get(scope=record.scope, idempotency_key=record.idempotency_key)
            if existing is None:
                raise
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

        persisted = self._record_by_key(scope=record.scope, idempotency_key=record.idempotency_key)
        return CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.RESERVED,
            record=persisted,
            reason="idempotency key reserved.",
        )

    def complete(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        trace_event_id: str | None,
        trace_event_sequence: int | None,
        now: str,
    ) -> CommandIdempotencyRecord:
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        normalized_trace_event_id, normalized_trace_event_sequence = _trace_pair_values(
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
        )
        cursor = self._connection.execute(
            """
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
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (
                CommandIdempotencyRecordState.COMPLETED.value,
                _normalize_optional_text("selected_provider_id", selected_provider_id),
                _normalize_optional_text("invocation_id", invocation_id),
                normalized_trace_event_id,
                normalized_trace_event_sequence,
                require_non_empty("now", now),
                *_scope_key(normalized_scope),
                normalized_key,
            ),
        )
        if cursor.rowcount == 0:
            raise CommandIdempotencyValidationError("command idempotency record not found.")
        return self._record_by_key(scope=normalized_scope, idempotency_key=normalized_key)

    def fail(
        self,
        *,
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
        normalized_scope = _validate_scope(scope)
        normalized_key = validate_idempotency_key(idempotency_key)
        normalized_trace_event_id, normalized_trace_event_sequence = _trace_pair_values(
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
        )
        cursor = self._connection.execute(
            """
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
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (
                CommandIdempotencyRecordState.FAILED.value,
                _normalize_optional_text("selected_provider_id", selected_provider_id),
                _normalize_optional_text("invocation_id", invocation_id),
                normalized_trace_event_id,
                normalized_trace_event_sequence,
                _normalize_bounded_text(
                    "failure_category",
                    failure_category,
                    max_length=MAX_FAILURE_CATEGORY_LENGTH,
                ),
                _normalize_bounded_text(
                    "failure_reason",
                    failure_reason,
                    max_length=MAX_FAILURE_REASON_LENGTH,
                ),
                require_non_empty("now", now),
                *_scope_key(normalized_scope),
                normalized_key,
            ),
        )
        if cursor.rowcount == 0:
            raise CommandIdempotencyValidationError("command idempotency record not found.")
        return self._record_by_key(scope=normalized_scope, idempotency_key=normalized_key)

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
        self._connection.execute(
            """
            DELETE FROM command_idempotency
            WHERE expires_at <= ?
            """,
            (require_non_empty("now", now),),
        )


def _record_from_row(row: sqlite3.Row) -> CommandIdempotencyRecord:
    scope = CommandIdempotencyScope(
        command_name=row["command_name"],
        command_origin=row["command_origin"],
        authority_scope=row["authority_scope"],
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


def _validate_scope(scope: CommandIdempotencyScope) -> CommandIdempotencyScope:
    if not isinstance(scope, CommandIdempotencyScope):
        raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
    return scope


def _scope_key(scope: CommandIdempotencyScope) -> tuple[str, str, str, str, str, str]:
    normalized_scope = _validate_scope(scope)
    return (
        normalized_scope.command_name,
        normalized_scope.command_origin,
        normalized_scope.authority_scope,
        _optional_to_db(normalized_scope.caller_plugin_id),
        _optional_to_db(normalized_scope.capability_name),
        _optional_to_db(normalized_scope.requested_provider_id),
    )


def _normalize_optional_text(field_name: str, value: str | None) -> str:
    if value is None:
        return ""
    return require_non_empty(field_name, value)


def _normalize_bounded_text(field_name: str, value: str, *, max_length: int) -> str:
    normalized = require_non_empty(field_name, value)
    if len(normalized) > max_length:
        raise CommandIdempotencyValidationError(f"{field_name} is too long.")
    return normalized


def _optional_to_db(value: str | None) -> str:
    return "" if value is None else value


def _optional_from_db(value: str) -> str | None:
    return None if value == "" else value


def _trace_pair_values(
    *,
    trace_event_id: str | None,
    trace_event_sequence: int | None,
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
