"""Field order and exact record validation for mapping-based computer stores."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.data_layer.common.agent_custody.computer.columns import (
    _AUTHORITY_COLUMNS,
    _CHALLENGE_COLUMNS,
    _OPERATION_COLUMNS,
    _RUN_OPERATION_COLUMNS,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
    create_intent_sequential_run_computer_operation,
    validate_sequential_run_computer_execution_terminal_intent,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentSessionMetadataValidationError,
)
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    parse_computer_execution_intent_fact,
    validate_computer_execution_intent_operation,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    parse_computer_execution_operation_record,
    revalidate_computer_execution_operation_record,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    parse_computer_execution_terminal_fact,
    validate_computer_execution_terminal_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    parse_computer_supervised_authority,
    parse_computer_supervised_challenge,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.domain.substrate.events import Event, EventValidationError
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SHA256_PATTERN = re.compile("^sha256:[0-9a-f]{64}$", re.ASCII)


def _challenge_from_row(row: Mapping[str, object]) -> ComputerSupervisedChallenge:
    try:
        return parse_computer_supervised_challenge(
            {column: row[column] for column in _CHALLENGE_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised challenge is invalid.") from exc


def _authority_from_row(row: Mapping[str, object]) -> ComputerSupervisedAuthority:
    try:
        return parse_computer_supervised_authority(
            {column: row[column] for column in _AUTHORITY_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised authority is invalid.") from exc


def _operation_from_row(row: Mapping[str, object]) -> ComputerExecutionOperationRecord:
    try:
        return parse_computer_execution_operation_record(
            {column: row[column] for column in _OPERATION_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "durable computer execution operation is invalid."
        ) from exc


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    return value


def _require_timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionPersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    return parsed


def _payload_values(payload: dict[str, object], columns: tuple[str, ...]) -> tuple[object, ...]:
    return tuple(payload[column] for column in columns)


def _revalidate_challenge(value: object) -> ComputerSupervisedChallenge:
    try:
        return revalidate_computer_supervised_challenge(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised challenge is not an exact durable value."
        ) from exc


def _revalidate_authority(value: object) -> ComputerSupervisedAuthority:
    try:
        return revalidate_computer_supervised_authority(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised authority is not an exact durable value."
        ) from exc


def _revalidate_operation(value: object) -> ComputerExecutionOperationRecord:
    try:
        return revalidate_computer_execution_operation_record(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution operation is not an exact durable value."
        ) from exc


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical SHA-256 digest.")
    return value


def decode_json(value):
    return to_json_compatible(
        json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)
    )


def encode_canonical_json(value, *, ensure_ascii=False):
    return json.dumps(
        to_json_compatible(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=ensure_ascii,
        allow_nan=False,
    )


def _admitted_intent_fact(
    event: Event,
    intent_event_id: str,
    *,
    challenge: ComputerSupervisedChallenge | None,
    authority: ComputerSupervisedAuthority | None,
    parse_intent,
) -> ComputerExecutionIntentFact:
    if challenge is None or authority is None:
        raise ComputerExecutionPersistenceError(
            "canonical computer execution intent lacks its admission records."
        )
    try:
        fact = parse_intent(event.payload, challenge=challenge, authority=authority)
    except ComputerExecutionFactValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "canonical computer execution intent is invalid."
        ) from exc
    if event.actor_id != fact.actor_id or intent_event_id != event.id:
        raise ComputerExecutionPersistenceError(
            "canonical computer execution intent identity is invalid."
        )
    return fact


def _terminal_evidence_for_operation(
    events,
    *,
    operation: ComputerExecutionOperationRecord,
    intent: ComputerExecutionIntentFact,
    require_uuid,
    parse_terminal,
) -> tuple[tuple[Event, ComputerExecutionTerminalFact], ...]:
    evidence: list[tuple[Event, ComputerExecutionTerminalFact]] = []
    for event in events:
        try:
            candidate_operation_id = require_uuid(
                "terminal operation_id", event.payload.get("operation_id")
            )
        except ComputerExecutionPersistenceError as exc:
            message = (
                "terminal operation lacks its exact canonical fact."
                if event.id == operation.terminal_event_id
                else "canonical computer execution terminal is invalid."
            )
            raise ComputerExecutionPersistenceError(message) from exc
        if candidate_operation_id != operation.operation_id:
            continue
        if event.actor_id != operation.actor_id:
            raise ComputerExecutionPersistenceError(
                "terminal operation lacks its exact canonical fact."
            )
        try:
            fact = parse_terminal(
                event.payload, intent=intent, intent_event_id=operation.intent_event_id
            )
        except ComputerExecutionFactValidationError as exc:
            message = (
                "terminal operation lacks its exact canonical fact."
                if event.id == operation.terminal_event_id
                else "canonical computer execution terminal is invalid."
            )
            raise ComputerExecutionPersistenceError(message) from exc
        evidence.append((event, fact))
    return tuple(evidence)


def _terminal_validation_inputs(reader, operation, intent):
    intent_event = reader._required_event(
        operation.intent_event_id,
        expected_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        expected_actor_id=operation.actor_id,
    )
    evidence = reader.canonical_terminal_evidence_for_operation(operation=operation, intent=intent)
    return intent_event, evidence


def _validate_terminal_evidence(
    evidence: tuple[tuple[Event, ComputerExecutionTerminalFact], ...],
    *,
    intent_event: Event,
    intent: ComputerExecutionIntentFact,
    operation: ComputerExecutionOperationRecord,
) -> None:
    if len(evidence) != 1 or evidence[0][0].id != operation.terminal_event_id:
        raise ComputerExecutionPersistenceError(
            "terminal operation has ambiguous canonical terminal evidence."
        )
    event, fact = evidence[0]
    if event.sequence <= intent_event.sequence:
        raise ComputerExecutionPersistenceError(
            "terminal event does not follow its canonical intent event."
        )
    try:
        validate_computer_execution_terminal_operation(
            fact,
            intent=intent,
            intent_event_id=operation.intent_event_id,
            operation=operation,
            terminal_event_id=event.id,
        )
    except ComputerExecutionFactValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "terminal operation lacks its exact canonical fact."
        ) from exc


def _operation_is_quarantining(
    self,
    operation: ComputerExecutionOperationRecord,
    *,
    intent: ComputerExecutionIntentFact,
    intent_event_id: str,
) -> bool:
    try:
        validate_computer_execution_intent_operation(
            intent, operation=operation, intent_event_id=intent_event_id
        )
    except ComputerExecutionFactValidationError:
        return True
    return (
        operation.state is ComputerExecutionOperationState.INTENT_RECORDED
        or not self._terminal_projection_is_proven(operation, intent=intent)
    )


def _intent_fact_from_event(self, event: Event) -> ComputerExecutionIntentFact:
    intent_event_id = _require_uuid("intent_event_id", event.id)
    challenge_id = _require_uuid("intent challenge_id", event.payload.get("challenge_id"))
    authority_id = _require_uuid("intent authority_id", event.payload.get("authority_id"))
    challenge = self._admission_records.get_challenge(challenge_id)
    authority = self._admission_records.get_authority(authority_id)
    return _admitted_intent_fact(
        event,
        intent_event_id,
        challenge=challenge,
        authority=authority,
        parse_intent=parse_computer_execution_intent_fact,
    )


def validate_terminal_fact(
    self, *, operation: ComputerExecutionOperationRecord, intent: ComputerExecutionIntentFact
) -> None:
    if operation.terminal_event_id is None:
        raise ComputerExecutionPersistenceError(
            "terminal operation lacks its canonical event identity."
        )
    intent_event, evidence = _terminal_validation_inputs(self, operation, intent)
    _validate_terminal_evidence(
        evidence, intent_event=intent_event, intent=intent, operation=operation
    )


def canonical_terminal_evidence_for_operation(
    self, *, operation: ComputerExecutionOperationRecord, intent: ComputerExecutionIntentFact
) -> tuple[tuple[Event, ComputerExecutionTerminalFact], ...]:
    return _terminal_evidence_for_operation(
        self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE
        ),
        operation=operation,
        intent=intent,
        require_uuid=_require_uuid,
        parse_terminal=parse_computer_execution_terminal_fact,
    )


def _terminal_projection_is_proven(
    self, operation: ComputerExecutionOperationRecord, *, intent: ComputerExecutionIntentFact
) -> bool:
    try:
        self.validate_terminal_fact(operation=operation, intent=intent)
    except ComputerExecutionPersistenceError:
        return False
    return True


def _canonical_intent_evidence(self) -> tuple[tuple[Event, ComputerExecutionIntentFact], ...]:
    evidence: list[tuple[Event, ComputerExecutionIntentFact]] = []
    for event in self._canonical_events_in_fixed_pages(
        event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE
    ):
        evidence.append((event, self._intent_fact_from_event(event)))
    return tuple(evidence)


def _canonical_run_quarantining_locks(
    self, *, excluded_operation: SequentialRunComputerOperationRecord | None = None
) -> tuple[tuple[int, str], ...]:
    """Return unresolved run locks from the append-only event ledger.

    A run-delegated intent is cleared only by exactly one later terminal
    event from the same ledger actor whose complete domain value validates
    against that exact intent. Operation and reservation tables are useful
    projections, but neither is authority for releasing the resource.
    """
    terminals = tuple(
        self._canonical_events_in_fixed_pages(
            event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
        )
    )
    quarantining: list[tuple[int, str]] = []
    for intent_event in self._canonical_events_in_fixed_pages(
        event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
    ):
        lock = self._unresolved_run_lock(
            intent_event, terminals=terminals, excluded_operation=excluded_operation
        )
        if lock is not None:
            quarantining.append(lock)
    return tuple(quarantining)


def _unresolved_run_lock(self, intent_event, *, terminals, excluded_operation):
    intent = _run_intent_from_event(intent_event)
    actor = self._run_intent_actor_from_job(intent, intent_event=intent_event)
    if _run_terminal_clears_intent(
        terminals, intent_event=intent_event, intent=intent, expected_actor_id=actor
    ):
        return None
    if excluded_operation is not None and _run_intent_matches_operation(
        intent_event, intent=intent, operation=excluded_operation
    ):
        return None
    return intent_event.sequence, intent.payload["physical_resource_lock_id"]


def _quarantine_locks_before_reservations(reader, *, excluded_operation) -> list[str]:
    """Collect canonical locks in event order, then retain surviving run projections."""
    reader._raise_for_orphan_operation_projection()
    canonical_locks = []
    for event, fact in reader._canonical_intent_evidence():
        try:
            operation = reader._operation_projection_for_intent(event)
        except ComputerExecutionPersistenceError:
            operation = None
        if operation is None or reader._operation_is_quarantining(
            operation, intent=fact, intent_event_id=event.id
        ):
            canonical_locks.append((event.sequence, fact.physical_resource_lock_id))
    canonical_locks.extend(
        reader._canonical_run_quarantining_locks(excluded_operation=excluded_operation)
    )
    locks = [lock for _, lock in sorted(canonical_locks)]
    locks.extend(
        reader._run_intent_recorded_projection_locks(excluded_operation=excluded_operation)
    )
    return locks


def _locks_with_reservations(locks, rows, *, excluded_operation) -> tuple[str, ...]:
    locks.extend(
        row["physical_resource_lock_id"]
        for row in rows
        if excluded_operation is None
        or not _reservation_matches_operation(row, operation=excluded_operation)
    )
    # The application also validates these opaque identities before disclosure.
    return tuple(dict.fromkeys(locks))


def _exact_run_exclusion(reader, operation) -> SequentialRunComputerOperationRecord:
    if (
        type(operation) is not SequentialRunComputerOperationRecord
        or reader._transactions._connection is not reader._connection
    ):
        raise ValueError
    exact = SequentialRunComputerOperationRecord(operation.payload)
    if exact != operation or exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
        raise ValueError
    return exact


def _require_exact_run_intent(reader, operation) -> None:
    matches = []
    for event in reader._canonical_events_in_fixed_pages(
        event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
    ):
        intent = _run_intent_from_event(event)
        if intent.operation_id == operation.operation_id:
            matches.append((event, intent))
    if len(matches) != 1 or not _run_intent_matches_operation(
        matches[0][0], intent=matches[0][1], operation=operation
    ):
        raise ComputerExecutionPersistenceError(
            "excluded run-delegated computer operation lacks exact canonical intent."
        )
    event, intent = matches[0]
    _require_active_run_intent(reader, operation, event=event, intent=intent)


def _require_active_run_intent(reader, operation, *, event, intent) -> None:
    """Check the matched intent's Job actor and reject any terminal before exclusion."""
    expected_actor = reader._run_intent_actor_from_job(intent, intent_event=event)
    if (
        expected_actor is None
        or event.actor_id != expected_actor
        or any(
            terminal.payload.get("operation_id") == operation.operation_id
            for terminal in reader._canonical_events_in_fixed_pages(
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
            )
        )
    ):
        raise ComputerExecutionPersistenceError(
            "excluded run-delegated computer intent lineage is not active and exact."
        )


def _require_exact_run_projection(rows, operation) -> None:
    if (
        len(rows) != 1
        or SequentialRunComputerOperationRecord(
            {column: rows[0][column] for column in _RUN_OPERATION_COLUMNS}
        )
        != operation
    ):
        raise ComputerExecutionPersistenceError(
            "excluded run-delegated computer projection does not match."
        )


def _require_exact_run_reservation(reservations, operation) -> None:
    if len(reservations) != 1 or not _reservation_matches_operation(
        reservations[0], operation=operation
    ):
        raise ComputerExecutionPersistenceError(
            "excluded run-delegated computer operation lacks its exact reservation."
        )


def _run_projection_locks(rows, *, excluded_operation) -> tuple[str, ...]:
    """Refuse malformed rows and retain every surviving intent except the proven owner."""
    locks: list[str] = []
    for row in rows:
        try:
            operation = SequentialRunComputerOperationRecord(
                {column: row[column] for column in _RUN_OPERATION_COLUMNS}
            )
        except (
            IndexError,
            KeyError,
            TypeError,
            ValueError,
            SequentialRunComputerExecutionValidationError,
        ) as exc:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent projection is invalid."
            ) from exc
        if operation.state is not SequentialRunComputerOperationState.INTENT_RECORDED:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent projection has invalid state."
            )
        if excluded_operation is not None and operation == excluded_operation:
            continue
        locks.append(operation.payload["physical_resource_lock_id"])
    return tuple(locks)


def _run_intent_matches_operation(event, *, intent, operation):
    return (
        create_intent_sequential_run_computer_operation(intent=intent, intent_event_id=event.id)
        == operation
    )


def _reservation_matches_operation(row, *, operation):
    return all(
        row[column] == value
        for column, value in (
            ("physical_resource_lock_id", operation.payload["physical_resource_lock_id"]),
            ("operation_schema_id", SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID),
            ("operation_id", operation.operation_id),
            ("reserved_at", operation.payload["created_at"]),
        )
    )


def _run_intent_from_event(event: Event) -> SequentialRunComputerExecutionIntent:
    try:
        return SequentialRunComputerExecutionIntent(event.payload)
    except SequentialRunComputerExecutionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "canonical run-delegated computer intent is invalid."
        ) from exc


def _run_terminal_clears_intent(
    terminals: tuple[Event, ...],
    *,
    intent_event: Event,
    intent: SequentialRunComputerExecutionIntent,
    expected_actor_id: str | None,
) -> bool:
    candidates = tuple(
        event for event in terminals if event.payload.get("operation_id") == intent.operation_id
    )
    if (
        expected_actor_id is None
        or intent_event.actor_id != expected_actor_id
        or len(candidates) != 1
    ):
        return False
    event = candidates[0]
    if event.sequence <= intent_event.sequence or event.actor_id != expected_actor_id:
        return False
    try:
        terminal = SequentialRunComputerExecutionTerminal(event.payload)
        validate_sequential_run_computer_execution_terminal_intent(
            terminal, intent=intent, intent_event_id=intent_event.id
        )
    except SequentialRunComputerExecutionValidationError:
        return False
    return True


def recorded_job_actor(row, *, intent, intent_event: Event, read_created) -> str | None:
    """Prove the Job projection, unique creation event and intent lineage together."""
    if row is None or row["job_type"] != "agent.run.v1":
        return None
    raw = row["payload_json"]
    if type(raw) is not str or row["id"] != intent.payload["job_id"]:
        return None
    try:
        metadata = validate_recorded_sequential_agent_run_job_metadata(decode_json(raw))
    except ValueError, SequentialAgentSessionMetadataValidationError:
        return None
    # Server scalar writers emit literal Unicode. Batch allocation escapes all
    # non-ASCII characters. Require one exact Job encoding, never a mixture.
    if raw != encode_canonical_json(metadata) and raw != encode_canonical_json(
        metadata, ensure_ascii=True
    ):
        return None
    created_matches = read_created(job_id=intent.payload["job_id"])
    if len(created_matches) != 1:
        return None
    created_event = created_matches[0]
    expected_created_payload = {
        "job_id": row["id"],
        "job_type": row["job_type"],
        "state": "queued",
        "payload": dict(metadata),
    }
    if (
        created_event.sequence >= intent_event.sequence
        or created_event.actor_id != metadata["initiator"]["actor_id"]
        or created_event.payload != expected_created_payload
    ):
        return None
    actor_id = metadata.get("agent_provider_plugin_id")
    expected_lineage = (
        (metadata.get("invocation_id"), intent.payload["invocation_id"]),
        (metadata.get("delegation_id"), intent.payload["delegation_id"]),
        (metadata.get("delegation_scope_digest"), intent.payload["delegation_scope_digest"]),
        (metadata.get("plan_commitment"), intent.payload["plan_commitment"]),
        (metadata.get("binding_digest"), intent.payload["agent_binding_digest"]),
    )
    if any(actual != expected for actual, expected in expected_lineage):
        return None
    assert type(actor_id) is str
    return actor_id


def _canonical_event_from_parsed(
    row: Mapping[str, object],
    *,
    parse_event,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
    expected_source: str,
) -> Event:
    try:
        event = parse_event(row)
        canonical_payload = encode_canonical_json(dict(event.payload))
    except (EventValidationError, ValueError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event is invalid."
        ) from exc
    if (
        (expected_event_id is not None and event.id != expected_event_id)
        or event.event_type != expected_type
        or event.source != expected_source
        or (expected_actor_id is not None and event.actor_id != expected_actor_id)
        or row["payload_json"] != canonical_payload
    ):
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event identity is invalid."
        )
    return event


def _challenge_from_required_row(
    row: Mapping[str, object] | None,
) -> ComputerSupervisedChallenge:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised challenge write returned no durable record."
        )
    return _challenge_from_row(row)


def _authority_from_required_row(
    row: Mapping[str, object] | None,
) -> ComputerSupervisedAuthority:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised authority write returned no durable record."
        )
    return _authority_from_row(row)


def _operation_from_required_row(
    row: Mapping[str, object] | None,
) -> ComputerExecutionOperationRecord:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "computer execution operation write returned no durable record."
        )
    return _operation_from_row(row)


def _timestamp_value(value: str) -> datetime:
    return _require_timestamp("timestamp", value)
