"""Exact scoped command receipts in the caller's Oracle transaction."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from datetime import UTC, datetime
from types import MappingProxyType

from oracledb import Connection

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.canonical_commands.command_receipts import (
    command_receipt_write,
    expiry_already_checked,
)
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SCOPE_FIELDS = (
    "command_name",
    "command_origin",
    "authority_scope",
    "caller_plugin_id",
    "capability_name",
    "requested_provider_id",
    "profile_namespace",
)
_RECEIPT_CLOBS = frozenset(
    (*_SCOPE_FIELDS[:-1], "selected_provider_id", "invocation_id", "trace_event_id")
)
_DUPLICATES = {
    CommandIdempotencyRecordState.IN_PROGRESS: (
        CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
    ),
    CommandIdempotencyRecordState.COMPLETED: CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
    CommandIdempotencyRecordState.FAILED: CommandIdempotencyReservationState.DUPLICATE_FAILED,
}


_RECEIPT_OPERATIONS = MappingProxyType(
    {
        "prune": "DELETE FROM command_idempotency WHERE expires_at <= :now",
        "reserve": """
        INSERT INTO command_idempotency (
            storage_key, command_name, command_origin, authority_scope,
            caller_plugin_id, capability_name, requested_provider_id, profile_namespace,
            idempotency_key, request_digest, state, selected_provider_id, invocation_id,
            trace_event_id, trace_event_sequence, failure_category, failure_reason,
            created_at, updated_at, expires_at
        ) SELECT
            :storage_key, :command_name, :command_origin, :authority_scope,
            :caller_plugin_id, :capability_name, :requested_provider_id, :profile_namespace,
            :idempotency_key, :request_digest, :state, :selected_provider_id, :invocation_id,
            :trace_event_id, :trace_event_sequence, :failure_category, :failure_reason,
            :created_at, :updated_at, :expires_at
        FROM dual WHERE NOT EXISTS (
            SELECT 1 FROM command_idempotency WHERE storage_key=:storage_key
        )
        """,
        "finish": """
        UPDATE command_idempotency SET state=:state,
            selected_provider_id=:selected_provider_id, invocation_id=:invocation_id,
            trace_event_id=:trace_event_id, trace_event_sequence=:trace_event_sequence,
            failure_category=:failure_category, failure_reason=:failure_reason,
            updated_at=:updated_at
        WHERE
        """,
    }
)


class OracleCommandIdempotencyRegistry:
    def __init__(self, connection: Connection, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    def _write(self, operation, parameters, *, expected=None):
        statement = _RECEIPT_OPERATIONS[operation]
        if operation == "finish":
            predicates = ["storage_key=:storage_key"]
            previous = _parameters(expected)
            previous.pop("storage_key")
            bindings = {}
            for name, value in previous.items():
                if value is None:
                    predicates.append(name + " IS NULL")
                    continue
                bind = "old_" + name
                bindings[bind] = value
                if name in _RECEIPT_CLOBS:
                    predicates.append(f"DBMS_LOB.COMPARE({name},:{bind})=0")
                else:
                    predicates.append(f"{name}=:{bind}")
            statement += " " + " AND ".join(predicates)
            parameters = bindings | parameters
        # INSERT ... SELECT and DBMS_LOB.COMPARE consume SQL expressions.
        # The native expression binder preserves long Unicode values as LOBs.
        clob_binds = tuple(
            name for name in parameters if name.removeprefix("old_") in _RECEIPT_CLOBS
        )
        original = command_implementations_current(_RECEIPT_IMPLEMENTATIONS, participants=(self,))
        if original and operation == "prune" and expiry_already_checked(self, parameters["now"]):
            return 0
        with command_receipt_write(self, self._transactions._scope, original=original):
            return execute(self._connection, statement, parameters, clob_parameters=clob_binds)

    def get(
        self, *, scope: CommandIdempotencyScope, idempotency_key: str
    ) -> CommandIdempotencyRecord | None:
        storage_key = _storage_key(scope, idempotency_key)
        stored = row(
            self._connection,
            "SELECT * FROM command_idempotency WHERE storage_key=:storage_key",
            {"storage_key": storage_key},
        )
        if stored is None:
            return None
        stored.pop("storage_key")
        stored_scope = CommandIdempotencyScope(**{name: stored.pop(name) for name in _SCOPE_FIELDS})
        # The bounded physical index is never authority for a scope. A collision
        # or corrupt index binding fails closed without revealing another receipt.
        if stored_scope != scope or stored["idempotency_key"] != idempotency_key:
            raise CommandIdempotencyValidationError("command receipt identity is inconsistent.")
        return CommandIdempotencyRecord(scope=stored_scope, **stored)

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
        normalized_now = _canonical_timestamp("now", now)
        normalized_expires = _canonical_timestamp("expires_at", expires_at)
        if normalized_expires <= normalized_now:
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
            expires_at=normalized_expires,
        )
        self._write(
            "prune",
            {"now": normalized_now},
        )
        # The Core writer serializes reservations. The unique key also fences
        # an independent insert. Read the actual row for both outcomes.
        inserted = self._write(
            "reserve",
            _parameters(record),
        )
        existing = self.get(scope=scope, idempotency_key=record.idempotency_key)
        if inserted == 0 and existing is not None:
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
        if inserted != 1 or existing != record:
            raise CommandIdempotencyValidationError("command receipt readback is inconsistent.")
        return CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.RESERVED,
            record=record,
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
        return self._finish(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            now=now,
            state=CommandIdempotencyRecordState.COMPLETED,
            failure_category=None,
            failure_reason=None,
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
            now=now,
            state=CommandIdempotencyRecordState.FAILED,
            failure_category=validate_failure_category(failure_category),
            failure_reason=validate_failure_reason(failure_reason),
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
        now: str,
        state: CommandIdempotencyRecordState,
        failure_category: str | None,
        failure_reason: str | None,
    ) -> CommandIdempotencyRecord:
        self._transactions.require_writable(self._connection)
        storage_key = _storage_key(scope, idempotency_key)
        expected = expected_reservation
        if (
            type(expected) is not CommandIdempotencyRecord
            or expected.scope != scope
            or expected.idempotency_key != idempotency_key
            or expected.state is not CommandIdempotencyRecordState.IN_PROGRESS
            or expected.trace_event_id is not None
            or expected.trace_event_sequence is not None
            or expected.failure_category is not None
            or expected.failure_reason is not None
        ):
            raise CommandIdempotencyValidationError(
                "expected_reservation must be the exact in-progress reservation."
            )
        if (trace_event_id is None) != (trace_event_sequence is None):
            raise CommandIdempotencyValidationError(
                "trace_event_id and trace_event_sequence must be paired."
            )
        finished = replace(
            expected,
            state=state,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=trace_event_id,
            trace_event_sequence=trace_event_sequence,
            failure_category=failure_category,
            failure_reason=failure_reason,
            updated_at=_canonical_timestamp("now", now),
        )
        # A separate SELECT FOR UPDATE advances Oracle's transaction step even
        # before the UPDATE. Match the entire expected row in the mutation.
        count = self._write(
            "finish",
            {
                "storage_key": storage_key,
                "state": state.value,
                "selected_provider_id": selected_provider_id,
                "invocation_id": invocation_id,
                "trace_event_id": trace_event_id,
                "trace_event_sequence": trace_event_sequence,
                "failure_category": failure_category,
                "failure_reason": failure_reason,
                "updated_at": finished.updated_at,
            },
            expected=expected,
        )
        stored = self.get(scope=scope, idempotency_key=idempotency_key)
        if count == 0:
            raise CommandIdempotencyValidationError(
                "command idempotency reservation is no longer current."
            )
        if count != 1 or stored != finished:
            raise CommandIdempotencyValidationError("command receipt readback is inconsistent.")
        return finished


def _storage_key(scope: CommandIdempotencyScope, idempotency_key: str) -> bytes:
    if not isinstance(scope, CommandIdempotencyScope):
        raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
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


def _canonical_timestamp(field_name: str, value: str) -> str:
    normalized = require_non_empty(field_name, value)
    try:
        parsed = datetime.strptime(normalized, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        ) from None
    if parsed.strftime(_TIMESTAMP_FORMAT) != normalized:
        raise CommandIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp with second precision."
        )
    return normalized


_RECEIPT_IMPLEMENTATIONS = capture_command_implementations(globals())
