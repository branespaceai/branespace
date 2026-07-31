from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Protocol

from branespace.data_layer.sqlite.computer_executions.records import (
    _OPERATION_COLUMNS_SQL,
    _operation_from_row,
    _require_uuid,
)
from branespace.data_layer.sqlite.events.store import event_from_row
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    encode_canonical_json,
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
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.ports.computer_executions import (
    ComputerExecutionPersistenceError,
)

_EVENT_COLUMNS_SQL = "sequence, id, event_type, actor_id, source, payload_json, created_at"


class _ComputerExecutionAdmissionRecordReader(Protocol):
    def get_challenge(
        self,
        challenge_id: str,
    ) -> ComputerSupervisedChallenge | None: ...

    def get_authority(
        self,
        authority_id: str,
    ) -> ComputerSupervisedAuthority | None: ...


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
        """Enumerate authoritative locks in first canonical intent-event order."""

        self._raise_for_orphan_operation_projection()
        locks: list[str] = []
        seen: set[str] = set()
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
            lock_id = fact.physical_resource_lock_id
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
        )


def _canonical_event_from_row(
    row: sqlite3.Row,
    *,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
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
        or event.source != COMPUTER_EXECUTION_EVENT_SOURCE
        or (expected_actor_id is not None and event.actor_id != expected_actor_id)
        or row["payload_json"] != canonical_payload
    ):
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event identity is invalid."
        )
    return event
