"""Native canonical computer quarantine inspection, mirroring the existing owner."""

from __future__ import annotations

from collections.abc import Iterator

from pymysql import Error

from branespace.data_layer.common.agent_custody.graph_sets.observations import (
    read_canonical_inventory,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.mysql.computer.records import (
    _RUN_OPERATION_COLUMNS,
    _canonical_event_from_row,
    _operation_from_row,
    _require_uuid,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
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
    COMPUTER_EXECUTION_EVENT_SOURCE,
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
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    parse_computer_execution_terminal_fact,
    validate_computer_execution_terminal_operation,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
)
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import records as _quarantine_records
from .records import MySQLComputerAdmissionReader


def _run_intent_matches_operation(event, *, intent, operation):
    return (
        create_intent_sequential_run_computer_operation(intent=intent, intent_event_id=event.id)
        == operation
    )


def _reservation_matches_operation(row, *, operation):
    return all(
        (
            row[column] == value
            for column, value in (
                ("physical_resource_lock_id", operation.payload["physical_resource_lock_id"]),
                ("operation_schema_id", SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID),
                ("operation_id", operation.operation_id),
                ("reserved_at", operation.payload["created_at"]),
            )
        )
    )


class MySQLComputerQuarantineReader:
    """Read canonical direct/run quarantine without admitting an execution owner."""

    def __init__(self, connection, transactions):
        self._connection = connection
        self._transactions = transactions
        self._admission_records = MySQLComputerAdmissionReader(connection)
        self._page_size = 256

    def list_quarantining_physical_resource_lock_ids(self):
        with authority_snapshot(self._connection, self._transactions):
            return read_canonical_inventory(
                self,
                ("computer_quarantine", self._page_size),
                self._read_locks,
                dialect="mysql",
                participant="computer_quarantine",
                implementations=_QUARANTINE_READERS,
                dependencies=_QUARANTINE_PROGRAM,
                additional_readers=(self._admission_records,),
            )

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self, *, operation: SequentialRunComputerOperationRecord
    ) -> tuple[str, ...]:
        """Prove the exact active ledger/projection/reservation triple first."""
        try:
            if (
                type(operation) is not SequentialRunComputerOperationRecord
                or self._transactions._connection is not self._connection
            ):
                raise ValueError
            exact = SequentialRunComputerOperationRecord(operation.payload)
            if (
                exact != operation
                or exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED
            ):
                raise ValueError
            with authority_snapshot(self._connection, self._transactions):
                self._require_exact_run_operation_exclusion_evidence(exact)
                return self._read_locks(excluded_operation=exact)
        except Error, ValueError, KeyError, IndexError, TypeError, TransactionScopeError:
            raise ComputerExecutionPersistenceError(
                "exact active computer operation exclusion is unavailable."
            ) from None

    def _read_locks(self, *, excluded_operation=None):
        self._raise_for_orphan_operation_projection()
        canonical_locks = []
        for event, fact in self._canonical_intent_evidence():
            try:
                operation = self._operation_projection_for_intent(event)
            except ComputerExecutionPersistenceError:
                operation = None
            if operation is None or self._operation_is_quarantining(
                operation, intent=fact, intent_event_id=event.id
            ):
                canonical_locks.append((event.sequence, fact.physical_resource_lock_id))
        canonical_locks.extend(
            self._canonical_run_quarantining_locks(excluded_operation=excluded_operation)
        )
        locks = [lock for _, lock in sorted(canonical_locks)]
        locks.extend(
            self._run_intent_recorded_projection_locks(excluded_operation=excluded_operation)
        )
        rows = native_rows(
            self._connection,
            "SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at FROM "
            "computer_execution_physical_resource_reservations ORDER BY reserved_at, operation_id",
            None,
        )
        locks.extend(
            row["physical_resource_lock_id"]
            for row in rows
            if excluded_operation is None
            or not _reservation_matches_operation(row, operation=excluded_operation)
        )
        return tuple(dict.fromkeys(locks))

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
            intent = self._run_intent_from_event(intent_event)
            expected_actor_id = self._run_intent_actor_from_job(intent, intent_event=intent_event)
            candidates = tuple(
                terminal_event
                for terminal_event in terminals
                if terminal_event.payload.get("operation_id") == intent.operation_id
            )
            quarantines = (
                expected_actor_id is None
                or intent_event.actor_id != expected_actor_id
                or len(candidates) != 1
                or (
                    not self._run_terminal_clears_intent(
                        candidates[0],
                        intent_event=intent_event,
                        intent=intent,
                        expected_actor_id=expected_actor_id,
                    )
                )
            )
            if quarantines:
                if excluded_operation is not None and _run_intent_matches_operation(
                    intent_event, intent=intent, operation=excluded_operation
                ):
                    continue
                quarantining.append(
                    (intent_event.sequence, intent.payload["physical_resource_lock_id"])
                )
        return tuple(quarantining)

    def _run_intent_recorded_projection_locks(
        self, *, excluded_operation: SequentialRunComputerOperationRecord | None = None
    ) -> tuple[str, ...]:
        """Retain intact orphan T1 projections as fail-closed quarantine.

        The event ledger remains canonical, but losing both an intent event and
        its common reservation cannot turn a surviving intent-recorded T1
        projection into permission to dispatch another effect.  A malformed
        projection is not safe enough to identify a lock and therefore makes
        the whole quarantine read unavailable.
        """
        try:
            rows = native_rows(
                self._connection,
                "SELECT schema_id, schema_version, operation_id, invocation_id, job_id, run_id, move_id, "
                "move_sequence, delegation_id, delegation_scope_digest, allowance_ordinal, "
                "physical_resource_lock_id, binding_digest, policy_digest, limits_digest, plan_commitment, "
                "operation_request_commitment, state, intent_event_id, terminal_event_id, provider_outcome, "
                "created_at, updated_at FROM agent_run_sequential_computer_operations WHERE state = "
                "'intent_recorded' ORDER BY created_at, operation_id",
                None,
            )
        except Error as exc:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent projections could not be read."
            ) from exc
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

    def _require_exact_run_operation_exclusion_evidence(
        self, operation: SequentialRunComputerOperationRecord
    ) -> None:
        matches = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE
        ):
            intent = self._run_intent_from_event(event)
            if intent.operation_id == operation.operation_id:
                matches.append((event, intent))
        if len(matches) != 1 or not _run_intent_matches_operation(
            matches[0][0], intent=matches[0][1], operation=operation
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer operation lacks exact canonical intent."
            )
        event, intent = matches[0]
        expected_actor = self._run_intent_actor_from_job(intent, intent_event=event)
        if (
            expected_actor is None
            or event.actor_id != expected_actor
            or any(
                terminal.payload.get("operation_id") == operation.operation_id
                for terminal in self._canonical_events_in_fixed_pages(
                    event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE
                )
            )
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer intent lineage is not active and exact."
            )
        rows = native_rows(
            self._connection,
            (
                "SELECT schema_id, schema_version, operation_id, invocation_id, job_id, "
                "run_id, move_id, move_sequence, delegation_id, delegation_scope_digest, "
                "allowance_ordinal, physical_resource_lock_id, binding_digest, policy_digest, "
                "limits_digest, plan_commitment, operation_request_commitment, state, "
                "intent_event_id, terminal_event_id, provider_outcome, created_at, updated_at "
                "FROM agent_run_sequential_computer_operations WHERE operation_id = %(1)s"
            ),
            (operation.operation_id,),
        )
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
        reservations = native_rows(
            self._connection,
            (
                "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                "reserved_at FROM computer_execution_physical_resource_reservations WHERE "
                "physical_resource_lock_id = %(1)s"
            ),
            (operation.payload["physical_resource_lock_id"],),
        )
        if len(reservations) != 1 or not _reservation_matches_operation(
            reservations[0], operation=operation
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer operation lacks its exact reservation."
            )

    def _run_intent_from_event(self, event: Event) -> SequentialRunComputerExecutionIntent:
        try:
            return SequentialRunComputerExecutionIntent(event.payload)
        except SequentialRunComputerExecutionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "canonical run-delegated computer intent is invalid."
            ) from exc

    def _run_intent_actor_from_job(
        self, intent: SequentialRunComputerExecutionIntent, *, intent_event: Event
    ) -> str | None:
        """Resolve the provider actor from exact immutable recorded Job lineage."""
        try:
            row = native_row(
                self._connection,
                "SELECT id, job_type, payload_json FROM jobs WHERE id = %(1)s",
                (intent.payload["job_id"],),
            )
        except Error as exc:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent Job lineage could not be read."
            ) from exc
        if row is None or row["job_type"] != "agent.run.v1":
            return None
        try:
            metadata = validate_recorded_sequential_agent_run_job_metadata(
                decode_json(row["payload_json"])
            )
        except ValueError, SequentialAgentSessionMetadataValidationError:
            return None
        if row["payload_json"] != encode_canonical_json(dict(metadata)):
            return None
        created_matches = self._canonical_job_created_events(job_id=intent.payload["job_id"])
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
        if any((actual != expected for actual, expected in expected_lineage)):
            return None
        assert type(actor_id) is str
        return actor_id

    def _canonical_job_created_events(self, *, job_id: str) -> tuple[Event, ...]:
        """Read at most two matching events; two already disproves uniqueness."""
        try:
            rows = native_rows(
                self._connection,
                (
                    "SELECT sequence, id, event_type, actor_id, source, payload_json, "
                    "created_at FROM events WHERE event_type = %(1)s AND source = %(2)s "
                    "AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.job_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.job_id')) COLLATE "
                    "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
                    "n, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)) = %(3)s ORDER BY "
                    "sequence LIMIT 2"
                ),
                (JOB_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE, job_id),
            )
        except Error as exc:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent Job event lineage could not be read."
            ) from exc
        return tuple(
            _canonical_event_from_row(
                row,
                expected_event_id=None,
                expected_type=JOB_CREATED_EVENT_TYPE,
                expected_actor_id=None,
                expected_source=RUNTIME_EVENT_SOURCE,
            )
            for row in rows
        )

    def _run_terminal_clears_intent(
        self,
        event: Event,
        *,
        intent_event: Event,
        intent: SequentialRunComputerExecutionIntent,
        expected_actor_id: str,
    ) -> bool:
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

    def _canonical_events_in_fixed_pages(self, *, event_type: str) -> Iterator[Event]:
        """Read exhaustive canonical evidence through fixed-size SQL pages."""
        after_sequence = 0
        while True:
            rows = native_rows(
                self._connection,
                (
                    "SELECT sequence, id, event_type, actor_id, source, payload_json, "
                    "created_at FROM events WHERE event_type = %(1)s AND source = %(2)s AND "
                    "sequence > %(3)s ORDER BY sequence LIMIT %(4)s"
                ),
                (event_type, COMPUTER_EXECUTION_EVENT_SOURCE, after_sequence, self._page_size),
            )
            if not rows:
                return
            for row in rows:
                event = _canonical_event_from_row(
                    row,
                    expected_event_id=None,
                    expected_type=event_type,
                    expected_actor_id=None,
                    expected_source=COMPUTER_EXECUTION_EVENT_SOURCE,
                )
                if event.sequence <= after_sequence:
                    raise ComputerExecutionPersistenceError(
                        "computer execution canonical event order is invalid."
                    )
                after_sequence = event.sequence
                yield event

    def _operation_projection_for_intent(
        self, event: Event
    ) -> ComputerExecutionOperationRecord | None:
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, operation_id, profile_id, state, actor_id, command_name, "
                "command_origin, authority_scope, challenge_id, authority_id, "
                "authority_digest, binding_digest, policy_digest, limits_digest, "
                "plan_commitment, physical_resource_lock_id, request_schema_id, warning_id, "
                "http_idempotency_request_digest, intent_event_id, terminal_event_id, "
                "provider_outcome, created_at, updated_at FROM computer_execution_operations "
                "WHERE intent_event_id = %(1)s"
            ),
            (event.id,),
        )
        return None if row is None else _operation_from_row(row)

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

    def _raise_for_orphan_operation_projection(self) -> None:
        row = native_row(
            self._connection,
            (
                "SELECT operation_id FROM computer_execution_operations operation WHERE NOT "
                "EXISTS ( SELECT 1 FROM events event WHERE event.id = "
                "operation.intent_event_id AND event.event_type = %(1)s AND event.source = "
                "%(2)s ) LIMIT 1"
            ),
            (COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE, COMPUTER_EXECUTION_EVENT_SOURCE),
        )
        if row is not None:
            raise ComputerExecutionPersistenceError(
                "computer execution operation lacks canonical intent evidence."
            )

    def _intent_fact_from_event(self, event: Event) -> ComputerExecutionIntentFact:
        intent_event_id = _require_uuid("intent_event_id", event.id)
        challenge_id = _require_uuid("intent challenge_id", event.payload.get("challenge_id"))
        authority_id = _require_uuid("intent authority_id", event.payload.get("authority_id"))
        challenge = self._admission_records.get_challenge(challenge_id)
        authority = self._admission_records.get_authority(authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent lacks its admission records."
            )
        try:
            fact = parse_computer_execution_intent_fact(
                event.payload, challenge=challenge, authority=authority
            )
        except ComputerExecutionFactValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent is invalid."
            ) from exc
        if event.actor_id != fact.actor_id or intent_event_id != event.id:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent identity is invalid."
            )
        return fact

    def validate_terminal_fact(
        self, *, operation: ComputerExecutionOperationRecord, intent: ComputerExecutionIntentFact
    ) -> None:
        if operation.terminal_event_id is None:
            raise ComputerExecutionPersistenceError(
                "terminal operation lacks its canonical event identity."
            )
        intent_event = self._required_event(
            operation.intent_event_id,
            expected_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            expected_actor_id=operation.actor_id,
        )
        evidence = self.canonical_terminal_evidence_for_operation(
            operation=operation, intent=intent
        )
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

    def canonical_terminal_evidence_for_operation(
        self, *, operation: ComputerExecutionOperationRecord, intent: ComputerExecutionIntentFact
    ) -> tuple[tuple[Event, ComputerExecutionTerminalFact], ...]:
        evidence: list[tuple[Event, ComputerExecutionTerminalFact]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE
        ):
            try:
                candidate_operation_id = _require_uuid(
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
                fact = parse_computer_execution_terminal_fact(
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

    def _terminal_projection_is_proven(
        self, operation: ComputerExecutionOperationRecord, *, intent: ComputerExecutionIntentFact
    ) -> bool:
        try:
            self.validate_terminal_fact(operation=operation, intent=intent)
        except ComputerExecutionPersistenceError:
            return False
        return True

    def _required_event(
        self, event_id: str, *, expected_type: str, expected_actor_id: str
    ) -> Event:
        row = native_row(
            self._connection,
            "SELECT sequence, id, event_type, actor_id, source, payload_json, created_at FROM events WHERE id = %(1)s",
            (event_id,),
        )
        if row is None:
            raise ComputerExecutionPersistenceError(
                "computer execution projection lacks its canonical event."
            )
        return _canonical_event_from_row(
            row,
            expected_event_id=event_id,
            expected_type=expected_type,
            expected_actor_id=expected_actor_id,
            expected_source=COMPUTER_EXECUTION_EVENT_SOURCE,
        )


_QUARANTINE_READERS = graph_reader_implementations(
    MySQLComputerQuarantineReader, MySQLComputerAdmissionReader
)
_QUARANTINE_PROGRAM = capture_command_implementations(globals()) + capture_command_implementations(
    vars(_quarantine_records), vars(_quarantine_records.execution_records)
)
