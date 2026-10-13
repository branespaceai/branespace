"""Direct execution evidence over PostgreSQL canonical events and reservations."""

from __future__ import annotations

from branespace.data_layer.postgresql.computer.quarantine import PostgreSQLComputerQuarantineReader
from branespace.data_layer.postgresql.computer.records import (
    _OPERATION_COLUMNS_SQL,
    _operation_from_row,
)
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    parse_computer_execution_intent_fact,
    validate_computer_execution_intent_operation,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionOperationState,
)
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError

_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"


class PostgreSQLDirectComputerEvidence(PostgreSQLComputerQuarantineReader):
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
            WHERE physical_resource_lock_id = %s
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
                WHERE intent_event_id = %s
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
