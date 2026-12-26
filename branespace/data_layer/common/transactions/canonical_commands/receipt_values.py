"""Command receipt values shared by native idempotency registries."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    require_non_empty,
    validate_idempotency_key,
)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _new_reservation(
    *,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    request_digest: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    now: str,
    expires_at: str,
) -> CommandIdempotencyRecord:
    return CommandIdempotencyRecord(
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


# SQLite and PostgreSQL bind each scope column, storing absent text as an empty string.
def _column_record(row) -> CommandIdempotencyRecord:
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


# MySQL, Oracle and SQL Server index a framed scope and key, then verify the row.
_SCOPE_FIELDS = (
    "command_name",
    "command_origin",
    "authority_scope",
    "caller_plugin_id",
    "capability_name",
    "requested_provider_id",
    "profile_namespace",
)


_DUPLICATES = {
    CommandIdempotencyRecordState.IN_PROGRESS: (
        CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
    ),
    CommandIdempotencyRecordState.COMPLETED: CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
    CommandIdempotencyRecordState.FAILED: CommandIdempotencyReservationState.DUPLICATE_FAILED,
}


def _indexed_duplicate(
    existing: CommandIdempotencyRecord, record: CommandIdempotencyRecord
) -> CommandIdempotencyReservationResult:
    conflict = existing.request_digest != record.request_digest
    return CommandIdempotencyReservationResult(
        state=CommandIdempotencyReservationState.CONFLICT
        if conflict
        else _DUPLICATES[existing.state],
        record=existing,
        reason="idempotency key reused for different request."
        if conflict
        else "idempotency key already has matching request.",
    )


def _indexed_record(stored, scope, idempotency_key) -> CommandIdempotencyRecord | None:
    if stored is None:
        return None
    stored.pop("storage_key")
    stored_scope = CommandIdempotencyScope(**{name: stored.pop(name) for name in _SCOPE_FIELDS})
    # The bounded physical index is never authority for a scope. A collision
    # or corrupt index binding fails closed without revealing another receipt.
    if stored_scope != scope or stored["idempotency_key"] != idempotency_key:
        raise CommandIdempotencyValidationError("command receipt identity is inconsistent.")
    return CommandIdempotencyRecord(scope=stored_scope, **stored)


def _storage_key(scope: CommandIdempotencyScope, idempotency_key: str) -> bytes:
    _validate_scope(scope)
    key = validate_idempotency_key(idempotency_key)
    # Typed JSON framing separates absent values and every tuple component. All
    # logical fields remain separate columns; this is only a bounded index key.
    framed = json.dumps(
        [*(getattr(scope, name) for name in _SCOPE_FIELDS), key],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(framed.encode("ascii")).digest()


def _parameters(record: CommandIdempotencyRecord) -> dict:
    parameters = asdict(record)
    parameters.update(parameters.pop("scope"))
    parameters["state"] = record.state.value
    parameters["storage_key"] = _storage_key(record.scope, record.idempotency_key)
    return parameters


def _indexed_timestamp(field_name: str, value: str) -> str:
    normalized = require_non_empty(field_name, value)
    try:
        parsed = datetime.strptime(normalized, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        ) from None
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != normalized:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        )
    return normalized
