from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Protocol

from branespace.data_layer.sqlite.computer_executions.records import (
    _OPERATION_COLUMNS_SQL,
    _operation_from_row,
    _require_uuid,
)
from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
    _reservation_row_matches_run_operation,
    _run_intent_matches_operation,
)
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerExecutionValidationError,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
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
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)

_EVENT_COLUMNS_SQL = "sequence, id, event_type, actor_id, source, payload_json, created_at"
_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"
_RUN_OPERATION_COLUMNS = (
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
_RUN_OPERATION_COLUMNS_SQL = ", ".join(_RUN_OPERATION_COLUMNS)


class _ComputerExecutionAdmissionRecordReader(Protocol):
    def get_challenge(
        self,
        challenge_id: str,
    ) -> ComputerSupervisedChallenge | None: ...

    def get_authority(
        self,
        authority_id: str,
    ) -> ComputerSupervisedAuthority | None: ...


def list_shared_quarantining_physical_resource_lock_ids(
    connection: sqlite3.Connection,
) -> tuple[str, ...]:
    """Compatibility bridge to the narrow shared-evidence module."""

    from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
        list_shared_quarantining_physical_resource_lock_ids as read_shared,
    )

    return read_shared(connection)


def list_shared_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
    connection: sqlite3.Connection,
    *,
    operation: SequentialRunComputerOperationRecord,
) -> tuple[str, ...]:
    """Compatibility bridge to the narrow shared-evidence module."""

    from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
        list_shared_quarantining_physical_resource_lock_ids_excluding_exact_run_operation as read_shared_excluding,
    )

    return read_shared_excluding(
        connection,
        operation=operation,
    )


class _SQLiteComputerExecutionEvidence:
    """Read and validate canonical event evidence without mutating persistence."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        admission_records: _ComputerExecutionAdmissionRecordReader,
        page_size: int,
    ) -> None:
        self._connection = connection
        self._admission_records = admission_records
        self._page_size = page_size

    def list_quarantining_operations(
        self,
    ) -> tuple[ComputerExecutionOperationRecord, ...]:
        """Enumerate diagnostic projections in canonical intent-event order."""

        self._raise_for_orphan_operation_projection()
        quarantining: list[ComputerExecutionOperationRecord] = []
        for event, fact in self._canonical_intent_evidence():
            operation = self._operation_projection_for_intent(event)
            if operation is None:
                raise ComputerExecutionPersistenceError(
                    "canonical computer execution intent lacks its operation projection."
                )
            if self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                quarantining.append(operation)
        return tuple(quarantining)

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Enumerate canonical quarantine plus common operational locks."""

        return self._list_quarantining_physical_resource_lock_ids(
            excluded_run_operation=None,
        )

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self,
        *,
        operation: SequentialRunComputerOperationRecord,
    ) -> tuple[str, ...]:
        """Enumerate quarantine after proving and excluding one exact run T1."""

        exact = SequentialRunComputerOperationRecord(operation.payload)
        if (
            exact != operation
            or exact.state is not SequentialRunComputerOperationState.INTENT_RECORDED
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer operation is invalid."
            )
        self._require_exact_run_operation_exclusion_evidence(exact)
        return self._list_quarantining_physical_resource_lock_ids(
            excluded_run_operation=exact,
        )

    def _list_quarantining_physical_resource_lock_ids(
        self,
        *,
        excluded_run_operation: SequentialRunComputerOperationRecord | None,
    ) -> tuple[str, ...]:
        """Enumerate canonical quarantine plus common operational locks."""

        self._raise_for_orphan_operation_projection()
        locks: list[str] = []
        seen: set[str] = set()
        canonical_locks: list[tuple[int, str]] = []
        for event, fact in self._canonical_intent_evidence():
            operation: ComputerExecutionOperationRecord | None
            try:
                operation = self._operation_projection_for_intent(event)
            except ComputerExecutionPersistenceError:
                operation = None
            if operation is not None and not self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                continue
            canonical_locks.append((event.sequence, fact.physical_resource_lock_id))
        canonical_locks.extend(
            self._canonical_run_quarantining_locks(
                excluded_operation=excluded_run_operation,
            )
        )
        for _, lock_id in sorted(canonical_locks):
            if lock_id not in seen:
                seen.add(lock_id)
                locks.append(lock_id)
        for lock_id in self._run_intent_recorded_projection_locks(
            excluded_operation=excluded_run_operation,
        ):
            if lock_id not in seen:
                seen.add(lock_id)
                locks.append(lock_id)
        rows = self._connection.execute(
            f"""
            SELECT physical_resource_lock_id, operation_schema_id,
                   operation_id, reserved_at
            FROM {_COMMON_RESERVATION_TABLE}
            ORDER BY reserved_at, operation_id
            """
        ).fetchall()
        for row in rows:
            lock_id = row["physical_resource_lock_id"]
            if excluded_run_operation is not None and _reservation_row_matches_run_operation(
                row,
                operation=excluded_run_operation,
            ):
                continue
            if lock_id not in seen:
                seen.add(lock_id)
                locks.append(lock_id)
        return tuple(locks)

    def physical_resource_is_quarantined_for_preparation(
        self,
        physical_resource_lock_id: str,
    ) -> bool:
        """Derive admission quarantine from canonical intent evidence.

        The operation projection's partial index can locate ordinary unresolved
        rows, but its absence cannot clear a resource whose canonical projection
        was moved, corrupted, or lost.
        """

        self._raise_for_orphan_operation_projection()
        if self.physical_resource_has_operational_reservation(physical_resource_lock_id):
            return True
        if self.run_delegated_physical_resource_is_quarantined(physical_resource_lock_id):
            return True
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            fact = self._intent_fact_from_event(event)
            if fact.physical_resource_lock_id != physical_resource_lock_id:
                continue
            try:
                operation = self._operation_projection_for_intent(event)
            except ComputerExecutionPersistenceError:
                return True
            if operation is None or self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                return True
        return False

    def run_delegated_physical_resource_is_quarantined(
        self,
        physical_resource_lock_id: str,
    ) -> bool:
        """Fail closed over run ledger truth and intact intent projections."""

        event_truth_quarantines = any(
            lock_id == physical_resource_lock_id
            for _, lock_id in self._canonical_run_quarantining_locks()
        )
        return event_truth_quarantines or physical_resource_lock_id in (
            self._run_intent_recorded_projection_locks()
        )

    def physical_resource_has_operational_reservation(
        self,
        physical_resource_lock_id: str,
        *,
        excluded_operation_id: str | None = None,
    ) -> bool:
        """Read the authoritative cross-profile operational reservation."""

        row = self._connection.execute(
            f"""
            SELECT operation_id
            FROM {_COMMON_RESERVATION_TABLE}
            WHERE physical_resource_lock_id = ?
            """,
            (physical_resource_lock_id,),
        ).fetchone()
        return row is not None and row["operation_id"] != excluded_operation_id

    def quarantining_operation_for_physical_resource_lock(
        self,
        physical_resource_lock_id: str,
        *,
        excluded_intent_event_id: str | None,
    ) -> ComputerExecutionOperationRecord | None:
        self._raise_for_orphan_operation_projection()
        quarantining: list[ComputerExecutionOperationRecord] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            if event.id == excluded_intent_event_id:
                continue
            fact = self._intent_fact_from_event(event)
            if fact.physical_resource_lock_id != physical_resource_lock_id:
                continue
            operation_row = self._connection.execute(
                f"""
                SELECT {_OPERATION_COLUMNS_SQL}
                FROM computer_execution_operations
                WHERE intent_event_id = ?
                """,
                (event.id,),
            ).fetchone()
            if operation_row is None:
                raise ComputerExecutionPersistenceError(
                    "canonical computer execution intent lacks its operation projection."
                )
            operation = _operation_from_row(operation_row)
            try:
                validate_computer_execution_intent_operation(
                    fact,
                    operation=operation,
                    intent_event_id=event.id,
                )
            except ComputerExecutionFactValidationError:
                quarantining.append(operation)
            else:
                if (
                    operation.state is ComputerExecutionOperationState.INTENT_RECORDED
                    or not self._terminal_projection_is_proven(
                        operation,
                        intent=fact,
                    )
                ):
                    quarantining.append(operation)
            if len(quarantining) > 1:
                break
        if len(quarantining) > 1:
            raise ComputerExecutionPersistenceError(
                "physical computer resource has ambiguous quarantining operations."
            )
        return None if not quarantining else quarantining[0]

    def _canonical_intent_evidence(
        self,
    ) -> tuple[tuple[Event, ComputerExecutionIntentFact], ...]:
        evidence: list[tuple[Event, ComputerExecutionIntentFact]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            evidence.append((event, self._intent_fact_from_event(event)))
        return tuple(evidence)

    def _canonical_run_quarantining_locks(
        self,
        *,
        excluded_operation: SequentialRunComputerOperationRecord | None = None,
    ) -> tuple[tuple[int, str], ...]:
        """Return unresolved run locks from the append-only event ledger.

        A run-delegated intent is cleared only by exactly one later terminal
        event from the same ledger actor whose complete domain value validates
        against that exact intent. Operation and reservation tables are useful
        projections, but neither is authority for releasing the resource.
        """

        terminals = tuple(
            self._canonical_events_in_fixed_pages(
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            )
        )
        quarantining: list[tuple[int, str]] = []
        for intent_event in self._canonical_events_in_fixed_pages(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
        ):
            intent = self._run_intent_from_event(intent_event)
            expected_actor_id = self._run_intent_actor_from_job(
                intent,
                intent_event=intent_event,
            )
            candidates = tuple(
                terminal_event
                for terminal_event in terminals
                if terminal_event.payload.get("operation_id") == intent.operation_id
            )
            quarantines = (
                expected_actor_id is None
                or intent_event.actor_id != expected_actor_id
                or len(candidates) != 1
                or not self._run_terminal_clears_intent(
                    candidates[0],
                    intent_event=intent_event,
                    intent=intent,
                    expected_actor_id=expected_actor_id,
                )
            )
            if quarantines:
                if excluded_operation is not None and _run_intent_matches_operation(
                    intent_event,
                    intent=intent,
                    operation=excluded_operation,
                ):
                    continue
                quarantining.append(
                    (
                        intent_event.sequence,
                        intent.payload["physical_resource_lock_id"],
                    )
                )
        return tuple(quarantining)

    def _run_intent_recorded_projection_locks(
        self,
        *,
        excluded_operation: SequentialRunComputerOperationRecord | None = None,
    ) -> tuple[str, ...]:
        """Retain intact orphan T1 projections as fail-closed quarantine.

        The event ledger remains canonical, but losing both an intent event and
        its common reservation cannot turn a surviving intent-recorded T1
        projection into permission to dispatch another effect.  A malformed
        projection is not safe enough to identify a lock and therefore makes
        the whole quarantine read unavailable.
        """

        try:
            rows = self._connection.execute(
                f"""
                SELECT {_RUN_OPERATION_COLUMNS_SQL}
                FROM agent_run_sequential_computer_operations
                WHERE state = 'intent_recorded'
                ORDER BY created_at, operation_id
                """
            ).fetchall()
        except sqlite3.Error as exc:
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
        self,
        operation: SequentialRunComputerOperationRecord,
    ) -> None:
        """Prove the exact ledger/projection/reservation triple before exclusion."""

        intent_matches: list[tuple[Event, SequentialRunComputerExecutionIntent]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
        ):
            intent = self._run_intent_from_event(event)
            if intent.operation_id == operation.operation_id:
                intent_matches.append((event, intent))
        if len(intent_matches) != 1 or not _run_intent_matches_operation(
            intent_matches[0][0],
            intent=intent_matches[0][1],
            operation=operation,
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer operation lacks exact canonical intent."
            )
        intent_event, intent = intent_matches[0]
        expected_actor_id = self._run_intent_actor_from_job(
            intent,
            intent_event=intent_event,
        )
        terminal_matches = tuple(
            event
            for event in self._canonical_events_in_fixed_pages(
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            )
            if event.payload.get("operation_id") == operation.operation_id
        )
        if (
            expected_actor_id is None
            or intent_event.actor_id != expected_actor_id
            or terminal_matches
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer intent lineage is not active and exact."
            )

        try:
            rows = self._connection.execute(
                f"""
                SELECT {_RUN_OPERATION_COLUMNS_SQL}
                FROM agent_run_sequential_computer_operations
                WHERE operation_id = ?
                """,
                (operation.operation_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer projection could not be read."
            ) from exc
        if len(rows) != 1:
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer projection is not unique."
            )
        try:
            projected = SequentialRunComputerOperationRecord(
                {column: rows[0][column] for column in _RUN_OPERATION_COLUMNS}
            )
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer projection is invalid."
            ) from exc
        if projected != operation:
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer projection does not match."
            )

        reservation_rows = self._connection.execute(
            f"""
            SELECT physical_resource_lock_id, operation_schema_id,
                   operation_id, reserved_at
            FROM {_COMMON_RESERVATION_TABLE}
            WHERE physical_resource_lock_id = ?
            """,
            (operation.payload["physical_resource_lock_id"],),
        ).fetchall()
        if len(reservation_rows) != 1 or not _reservation_row_matches_run_operation(
            reservation_rows[0],
            operation=operation,
        ):
            raise ComputerExecutionPersistenceError(
                "excluded run-delegated computer operation lacks its exact reservation."
            )

    def _run_intent_from_event(
        self,
        event: Event,
    ) -> SequentialRunComputerExecutionIntent:
        try:
            return SequentialRunComputerExecutionIntent(event.payload)
        except SequentialRunComputerExecutionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "canonical run-delegated computer intent is invalid."
            ) from exc

    def _run_intent_actor_from_job(
        self,
        intent: SequentialRunComputerExecutionIntent,
        *,
        intent_event: Event,
    ) -> str | None:
        """Resolve the provider actor from exact immutable recorded Job lineage."""

        try:
            row = self._connection.execute(
                "SELECT id, job_type, payload_json FROM jobs WHERE id = ?",
                (intent.payload["job_id"],),
            ).fetchone()
        except sqlite3.Error as exc:
            raise ComputerExecutionPersistenceError(
                "run-delegated computer intent Job lineage could not be read."
            ) from exc
        if row is None or row["job_type"] != "agent.run.v1":
            return None
        try:
            metadata = validate_recorded_sequential_agent_run_job_metadata(
                decode_json(row["payload_json"])
            )
        except JsonCodecError, SequentialAgentSessionMetadataValidationError:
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
            (
                metadata.get("delegation_scope_digest"),
                intent.payload["delegation_scope_digest"],
            ),
            (metadata.get("plan_commitment"), intent.payload["plan_commitment"]),
            (metadata.get("binding_digest"), intent.payload["agent_binding_digest"]),
        )
        if any(actual != expected for actual, expected in expected_lineage):
            return None
        assert type(actor_id) is str
        return actor_id

    def _canonical_job_created_events(self, *, job_id: str) -> tuple[Event, ...]:
        """Read at most two matching events; two already disproves uniqueness."""

        try:
            rows = self._connection.execute(
                f"""
                SELECT {_EVENT_COLUMNS_SQL}
                FROM events
                WHERE event_type = ?
                    AND source = ?
                    AND json_extract(payload_json, '$.job_id') = ?
                ORDER BY sequence
                LIMIT 2
                """,
                (JOB_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE, job_id),
            ).fetchall()
        except sqlite3.Error as exc:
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
                terminal,
                intent=intent,
                intent_event_id=intent_event.id,
            )
        except SequentialRunComputerExecutionValidationError:
            return False
        return True

    def _canonical_events_in_fixed_pages(
        self,
        *,
        event_type: str,
    ) -> Iterator[Event]:
        """Read exhaustive canonical evidence through fixed-size SQL pages."""

        after_sequence = 0
        while True:
            rows = self._connection.execute(
                f"""
                SELECT {_EVENT_COLUMNS_SQL}
                FROM events
                WHERE event_type = ?
                    AND source = ?
                    AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (
                    event_type,
                    COMPUTER_EXECUTION_EVENT_SOURCE,
                    after_sequence,
                    self._page_size,
                ),
            ).fetchall()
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
        self,
        event: Event,
    ) -> ComputerExecutionOperationRecord | None:
        row = self._connection.execute(
            f"""
            SELECT {_OPERATION_COLUMNS_SQL}
            FROM computer_execution_operations
            WHERE intent_event_id = ?
            """,
            (event.id,),
        ).fetchone()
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
                intent,
                operation=operation,
                intent_event_id=intent_event_id,
            )
        except ComputerExecutionFactValidationError:
            return True
        return (
            operation.state is ComputerExecutionOperationState.INTENT_RECORDED
            or not self._terminal_projection_is_proven(
                operation,
                intent=intent,
            )
        )

    def _raise_for_orphan_operation_projection(self) -> None:
        row = self._connection.execute(
            """
            SELECT operation_id
            FROM computer_execution_operations AS operation
            WHERE NOT EXISTS (
                SELECT 1
                FROM events AS event
                WHERE event.id = operation.intent_event_id
                    AND event.event_type = ?
                    AND event.source = ?
            )
            LIMIT 1
            """,
            (
                COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                COMPUTER_EXECUTION_EVENT_SOURCE,
            ),
        ).fetchone()
        if row is not None:
            raise ComputerExecutionPersistenceError(
                "computer execution operation lacks canonical intent evidence."
            )

    def validated_intent_fact(
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        challenge: ComputerSupervisedChallenge,
        authority: ComputerSupervisedAuthority,
    ) -> ComputerExecutionIntentFact:
        event = self._required_event(
            operation.intent_event_id,
            expected_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            expected_actor_id=operation.actor_id,
        )
        try:
            fact = parse_computer_execution_intent_fact(
                event.payload,
                challenge=challenge,
                authority=authority,
            )
            validate_computer_execution_intent_operation(
                fact,
                operation=operation,
                intent_event_id=event.id,
            )
        except ComputerExecutionFactValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "intent operation lacks its exact canonical fact."
            ) from exc
        matches = tuple(
            (candidate_event, candidate_fact)
            for candidate_event, candidate_fact in self._canonical_intent_evidence()
            if candidate_fact.operation_id == operation.operation_id
        )
        if len(matches) != 1 or matches[0][0].id != event.id or matches[0][1] != fact:
            raise ComputerExecutionPersistenceError(
                "computer execution operation has ambiguous canonical intent evidence."
            )
        return fact

    def _intent_fact_from_event(
        self,
        event: Event,
    ) -> ComputerExecutionIntentFact:
        intent_event_id = _require_uuid("intent_event_id", event.id)
        challenge_id = _require_uuid(
            "intent challenge_id",
            event.payload.get("challenge_id"),
        )
        authority_id = _require_uuid(
            "intent authority_id",
            event.payload.get("authority_id"),
        )
        challenge = self._admission_records.get_challenge(challenge_id)
        authority = self._admission_records.get_authority(authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent lacks its admission records."
            )
        try:
            fact = parse_computer_execution_intent_fact(
                event.payload,
                challenge=challenge,
                authority=authority,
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
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        intent: ComputerExecutionIntentFact,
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
            operation=operation,
            intent=intent,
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
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        intent: ComputerExecutionIntentFact,
    ) -> tuple[tuple[Event, ComputerExecutionTerminalFact], ...]:
        evidence: list[tuple[Event, ComputerExecutionTerminalFact]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
        ):
            try:
                candidate_operation_id = _require_uuid(
                    "terminal operation_id",
                    event.payload.get("operation_id"),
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
                    event.payload,
                    intent=intent,
                    intent_event_id=operation.intent_event_id,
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
        self,
        operation: ComputerExecutionOperationRecord,
        *,
        intent: ComputerExecutionIntentFact,
    ) -> bool:
        try:
            self.validate_terminal_fact(operation=operation, intent=intent)
        except ComputerExecutionPersistenceError:
            return False
        return True

    def _required_event(
        self,
        event_id: str,
        *,
        expected_type: str,
        expected_actor_id: str,
    ) -> Event:
        row = self._connection.execute(
            f"""
            SELECT {_EVENT_COLUMNS_SQL}
            FROM events
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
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


def _canonical_event_from_row(
    row: sqlite3.Row,
    *,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
    expected_source: str,
) -> Event:
    try:
        event = event_from_row(row)
        canonical_payload = encode_canonical_json(dict(event.payload))
    except (EventValidationError, JsonCodecError, IndexError, KeyError) as exc:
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
