"""ADR-123 computer T1, one exact ADR-122 effect, and computer T2 facts."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.errors import (
    SequentialComputerOperationApprovalExpired,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    clear_sequential_run_delegation_active_operation,
    quarantine_sequential_run_delegation_outcome_unknown,
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerExecutionTerminal,
    SequentialRunComputerOperationRecord,
    build_sequential_run_computer_execution_intent,
    build_sequential_run_computer_execution_terminal,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_execution_relation_participants,
    terminalize_sequential_run_computer_operation,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .contracts import (
    SequentialComputerCallbackIdentity,
    SequentialComputerCallbackPersistence,
    SequentialComputerOperationPreparation,
    SequentialComputerPhaseParticipants,
    require_running_computer_move,
)

_SIGNED_64_MAX = (1 << 63) - 1
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True, slots=True, repr=False)
class KnownSequentialComputerEffect:
    """One validated response plus the exact durable identities it terminalizes."""

    move_id: str
    callback_ordinal: int
    intent_event_id: str
    allowance_ordinal: int
    response: ComputerExecutionResponse = field(repr=False)


class SequentialComputerMoveFacts:
    """Computer-specific facts adapter used by the generic sequential lifecycle."""

    __slots__ = (
        "_captured_intent",
        "_captured_intent_event",
        "_captured_operation",
        "_captured_reservation",
        "_captured_relation",
        "_captured_terminal",
        "_captured_terminal_delegation",
        "_captured_terminal_event",
        "_approval_custody",
        "_expected_delegation",
        "_expected_callback_ordinal",
        "_expected_metadata",
        "_failure_code",
        "_handoff",
        "_identity",
        "_monotonic_now",
        "_operation_id",
        "_operation_request_commitment",
        "_persistence",
        "_preparation",
        "_provider_started",
        "_request",
        "_t1_confirmed",
        "_t1_attempted",
        "_t1_recorded_at",
        "_t2_attempted",
        "_t2_confirmed",
        "_timestamp_now",
    )

    def __init__(
        self,
        *,
        identity: SequentialComputerCallbackIdentity,
        persistence: SequentialComputerCallbackPersistence,
        preparation: SequentialComputerOperationPreparation,
        handoff: ComputerResourceOperationHandoff,
        expected_delegation: SequentialRunDelegation,
        expected_callback_ordinal: int | None,
        approval_custody: SequentialComputerOperationApprovalCustody | None,
        operation_id: str,
        operation_request_commitment: str,
        expected_metadata: Mapping[str, Any],
        request: ComputerExecutionRequest,
        timestamp_now: Callable[[], str],
        monotonic_now: Callable[[], int],
    ) -> None:
        if expected_callback_ordinal is not None and (
            type(expected_callback_ordinal) is not int or expected_callback_ordinal < 1
        ):
            raise ValueError("expected_callback_ordinal must be positive when supplied.")
        if approval_custody is not None and (
            type(approval_custody) is not SequentialComputerOperationApprovalCustody
        ):
            raise TypeError("approval_custody must be exact when supplied.")
        self._identity = identity
        self._persistence = persistence
        self._preparation = preparation
        self._handoff = handoff
        self._expected_delegation = expected_delegation
        self._expected_callback_ordinal = expected_callback_ordinal
        self._approval_custody = approval_custody
        self._operation_id = operation_id
        self._operation_request_commitment = operation_request_commitment
        self._expected_metadata = expected_metadata
        self._request = request
        self._timestamp_now = timestamp_now
        self._monotonic_now = monotonic_now
        self._t1_recorded_at: str | None = None
        self._captured_intent: SequentialRunComputerExecutionIntent | None = None
        self._captured_intent_event: Event | None = None
        self._captured_operation: SequentialRunComputerOperationRecord | None = None
        self._captured_reservation: ComputerExecutionPhysicalResourceReservation | None = None
        self._captured_terminal: SequentialRunComputerExecutionTerminal | None = None
        self._captured_terminal_event: Event | None = None
        self._captured_terminal_delegation: SequentialRunDelegation | None = None
        self._captured_relation: Relation | None = None
        self._t1_confirmed = False
        self._t1_attempted = False
        self._provider_started = False
        self._t2_attempted = False
        self._t2_confirmed = False
        self._failure_code: str | None = None

    @property
    def t1_confirmed(self) -> bool:
        return self._t1_confirmed

    @property
    def t1_attempted(self) -> bool:
        return self._t1_attempted

    @property
    def provider_started(self) -> bool:
        return self._provider_started

    @property
    def t2_attempted(self) -> bool:
        return self._t2_attempted

    @property
    def t2_confirmed(self) -> bool:
        return self._t2_confirmed

    @property
    def failure_code(self) -> str | None:
        return self._failure_code

    @property
    def t1_recorded_at(self) -> str | None:
        return self._t1_recorded_at

    @property
    def terminal_delegation(self) -> SequentialRunDelegation | None:
        return self._captured_terminal_delegation

    @property
    def terminal_operation(self) -> SequentialRunComputerOperationRecord | None:
        operation = self._captured_operation
        if operation is None or operation.state.value != "terminal_recorded":
            return None
        return operation

    def append_computer_execution_intent_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
        storage_phase,
    ) -> SequentialMoveIntentEvidence:
        persistence = self._persistence.for_phase(storage_phase, scope=scope)
        self._t1_attempted = True
        persistence.ledger.require_active(scope)
        # The same write transaction serializes current policy with approval
        # consumption and the irreversible allowance reservation below.
        policy = self._preparation.policy.payload
        persistence.read_policy(scope).require_permits(
            computer_allowance=policy["computer_allowance"],
            delegation_lifetime_seconds=policy["delegation_lifetime_seconds"],
        )
        t1_recorded_at = _require_timestamp(self._timestamp_now())
        self._t1_recorded_at = t1_recorded_at
        if (
            self._expected_callback_ordinal is not None
            and callback_ordinal != self._expected_callback_ordinal
        ):
            raise ValueError("computer Move ordinal does not match host admission.")
        require_running_computer_move(
            move,
            expected_metadata=self._expected_metadata,
            run_id=self._identity.run_id,
            callback_ordinal=callback_ordinal,
        )
        current = persistence.delegations.get(self._identity.delegation_id)
        if current is not None and (
            current.state is SequentialRunDelegationState.EXPIRED
            or (
                current.state is SequentialRunDelegationState.ACTIVE
                and _timestamp_value(t1_recorded_at) >= _timestamp_value(current.scope.expires_at)
            )
        ):
            self._failure_code = "computer_delegation_expired"
            raise ValueError("computer delegation expired before T1.")
        if current != self._expected_delegation:
            raise ValueError("computer delegation changed before T1.")
        if self._approval_custody is not None:
            try:
                self._approval_custody.consume_in_current_transaction(
                    scope=scope,
                    storage_phase=storage_phase,
                    preparation=self._preparation,
                    delegation=current,
                    request=self._request,
                    transitioned_at=t1_recorded_at,
                )
            except SequentialComputerOperationApprovalExpired:
                self._failure_code = "computer_operation_approval_expired"
                raise
        reserved = reserve_sequential_run_delegation_operation(
            current,
            expected_revision=current.revision,
            operation_id=self._operation_id,
            transitioned_at=t1_recorded_at,
        )
        if (
            reserved.revision != self._expected_metadata["delegation_revision_at_admission"]
            or reserved.allowance_reserved != self._expected_metadata["allowance_ordinal"]
        ):
            raise ValueError("computer T1 reservation does not match Move metadata.")
        persisted_delegation = persistence.delegations.compare_and_set(
            scope=scope,
            expected_revision=current.revision,
            expected_state=current.state,
            replacement=reserved,
        )
        if persisted_delegation != reserved:
            raise ValueError("computer delegation T1 RETURNING value is invalid.")
        intent = build_sequential_run_computer_execution_intent(
            delegation=reserved,
            operation_id=self._operation_id,
            invocation_id=self._identity.invocation_id,
            job_id=self._identity.job_id,
            run_id=self._identity.run_id,
            move_id=move.id,
            move_sequence=move.sequence,
            agent_binding_digest=self._identity.binding_digest,
            binding=self._preparation.binding,
            policy=self._preparation.policy,
            limits=self._preparation.limits,
            operation_request_commitment=self._operation_request_commitment,
            recorded_at=t1_recorded_at,
        )
        intent_event = persistence.ledger.append(
            event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
            payload=intent.payload,
        )
        operation = create_intent_sequential_run_computer_operation(
            intent=intent,
            intent_event_id=intent_event.id,
        )
        try:
            persisted_operation = persistence.operations.create_intent_operation(
                scope=scope,
                operation=operation,
            )
        except SequentialRunComputerExecutionResourceLockedError:
            self._failure_code = "computer_resource_unavailable"
            raise
        if persisted_operation != operation:
            raise ValueError("computer operation T1 RETURNING value is invalid.")
        self._captured_intent = intent
        self._captured_intent_event = intent_event
        self._captured_operation = operation
        return SequentialMoveIntentEvidence(
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            intent_event_id=intent_event.id,
        )

    def require_computer_execution_intent_readback(
        self,
        *,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
        storage_phase,
    ) -> None:
        persistence = self._persistence.for_phase(
            storage_phase,
            scope=storage_phase.scope,
        )
        intent = self._captured_intent
        event = self._captured_intent_event
        operation = self._captured_operation
        delegation = persistence.delegations.get(self._identity.delegation_id)
        expected_reservation = (
            ComputerExecutionPhysicalResourceReservation(
                physical_resource_lock_id=operation.payload["physical_resource_lock_id"],
                operation_schema_id=SEQUENTIAL_RUN_COMPUTER_OPERATION_RECORD_SCHEMA_ID,
                operation_id=operation.operation_id,
                reserved_at=operation.payload["created_at"],
            )
            if operation is not None
            else None
        )
        reservation = persistence.operations.get_physical_resource_reservation(
            self._preparation.physical_resource_lock_id
        )
        if (
            intent is None
            or event is None
            or operation is None
            or expected_reservation is None
            or reservation != expected_reservation
            or evidence.role is not SequentialMoveRole.COMPUTER_EXECUTION
            or evidence.intent_event_id != event.id
            or persistence.ledger.get_event(event.id) != event
            or persistence.operations.get_operation(self._operation_id) != operation
            or delegation is None
            or delegation.active_operation_id != self._operation_id
            or delegation.revision != self._expected_metadata["delegation_revision_at_admission"]
            or operation.payload["move_id"] != move.id
            or _matching_operation_events(
                persistence,
                event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
                operation_id=self._operation_id,
            )
            != (event,)
        ):
            raise SequentialMoveOutcomeUnknown("sequential computer T1 readback is uncertain.")
        if self._approval_custody is not None:
            self._approval_custody.require_consumed_readback(storage_phase=storage_phase)
        self._expected_delegation = delegation
        self._captured_reservation = reservation

    def acknowledge_intent_commit(self, *, move, intent):
        """Receive the lifecycle's acknowledged T1 only after native cleanup."""
        if (
            self._captured_intent_event is None
            or self._captured_reservation is None
            or intent.intent_event_id != self._captured_intent_event.id
            or self._captured_operation.payload["move_id"] != move.id
        ):
            raise SequentialMoveOutcomeUnknown("sequential computer T1 receipt is unavailable.")
        self._t1_confirmed = True

    def execute_effect(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[KnownSequentialComputerEffect]:
        if (
            not self._t1_confirmed
            or self._captured_intent_event is None
            or intent.intent_event_id != self._captured_intent_event.id
            or move.state is not MoveState.RUNNING
        ):
            raise SequentialMoveOutcomeUnknown("computer effect custody is uncertain.")
        try:
            request = revalidate_computer_execution_request_against_limits(
                self._request,
                limits=self._preparation.provider_limits,
            )
            self._handoff.claim()
            observed = self._monotonic_now()
            if type(observed) is not int or observed < 0:
                raise ValueError("computer monotonic clock is unavailable.")
            deadline = (
                observed + self._preparation.provider_limits.deadline_milliseconds * 1_000_000
            )
            if deadline > _SIGNED_64_MAX:
                raise ValueError("computer deadline overflows its signed domain.")
            self._provider_started = True
            raw = self._handoff.invoke(
                request=request,
                deadline_monotonic_ns=deadline,
                limits=self._preparation.provider_limits,
            )
            response = ComputerExecutionResponse.from_payload(
                raw.payload,
                contract_id=self._preparation.contract_id,
            )
            if raw != response:
                raise ValueError("computer provider response changed during validation.")
        except Exception as exc:
            self._quarantine_uncertain_provider_effect()
            raise SequentialMoveOutcomeUnknown(
                "sequential computer provider outcome is uncertain."
            ) from exc
        return SequentialMoveEffect(
            terminal_state=MoveState.COMPLETED,
            value=KnownSequentialComputerEffect(
                move_id=move.id,
                callback_ordinal=move.sequence,
                intent_event_id=intent.intent_event_id,
                allowance_ordinal=self._expected_metadata["allowance_ordinal"],
                response=response,
            ),
        )

    def append_computer_execution_terminal_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        storage_phase,
    ) -> SequentialMoveTerminalEvidence:
        persistence = self._persistence.for_phase(storage_phase, scope=scope)
        persistence.ledger.require_active(scope)
        known = _require_known_effect(effect, move=move, intent=intent)
        intent_value = self._captured_intent
        intent_event = self._captured_intent_event
        operation = self._captured_operation
        if intent_value is None or intent_event is None or operation is None:
            raise ValueError("computer T2 lacks exact T1 custody.")
        self._t2_attempted = True
        recorded_at = self._timestamp_now()
        terminal = build_sequential_run_computer_execution_terminal(
            intent=intent_value,
            intent_event_id=intent_event.id,
            response=known.response,
            recorded_at=recorded_at,
        )
        terminal_event = persistence.ledger.append(
            event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
            payload=terminal.payload,
        )
        terminal_operation = terminalize_sequential_run_computer_operation(
            operation,
            terminal=terminal,
            terminal_event_id=terminal_event.id,
        )
        persisted_operation = persistence.operations.terminalize_operation(
            scope=scope,
            expected=operation,
            replacement=terminal_operation,
        )
        if persisted_operation != terminal_operation:
            raise ValueError("computer operation T2 RETURNING value is invalid.")
        participants = sequential_run_computer_execution_relation_participants(
            move_id=move.id,
            intent_event_id=intent_event.id,
            terminal_event_id=terminal_event.id,
        )
        _require_relation_targets_unused(
            persistence,
            relation_type=SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
            participants=participants,
        )
        relation = persistence.ledger.create_relation_in_current_transaction(
            scope=scope,
            relation_type=SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
            participants=participants,
            actor_id=self._identity.agent_provider_plugin_id,
        )
        current = persistence.delegations.get(self._identity.delegation_id)
        if (
            current is None
            or current.active_operation_id != self._operation_id
            or current.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
                SequentialRunDelegationState.REVOKED,
            }
        ):
            raise ValueError("computer delegation cannot clear its T2 operation.")
        cleared = clear_sequential_run_delegation_active_operation(
            current,
            expected_revision=current.revision,
            operation_id=self._operation_id,
            transitioned_at=recorded_at,
        )
        persisted_delegation = persistence.delegations.compare_and_set(
            scope=scope,
            expected_revision=current.revision,
            expected_state=current.state,
            replacement=cleared,
        )
        if persisted_delegation != cleared:
            raise ValueError("computer delegation T2 RETURNING value is invalid.")
        self._captured_terminal = terminal
        self._captured_terminal_event = terminal_event
        self._captured_operation = terminal_operation
        self._captured_relation = relation
        self._captured_terminal_delegation = cleared
        return SequentialMoveTerminalEvidence(
            role=SequentialMoveRole.COMPUTER_EXECUTION,
            terminal_event_ids=(terminal_event.id,),
            relation_id=relation.id,
        )

    def require_computer_execution_terminal_readback(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
        storage_phase,
    ) -> None:
        persistence = self._persistence.for_phase(
            storage_phase,
            scope=storage_phase.scope,
        )
        known = _require_known_effect(effect, move=move, intent=intent)
        event = self._captured_terminal_event
        operation = self._captured_operation
        relation = self._captured_relation
        delegation = self._captured_terminal_delegation
        reservation = self._captured_reservation
        if (
            event is None
            or operation is None
            or relation is None
            or delegation is None
            or reservation is None
            or terminal.terminal_event_ids != (event.id,)
            or terminal.relation_id != relation.id
            or persistence.ledger.get_event(event.id) != event
            or persistence.operations.get_operation(self._operation_id) != operation
            or persistence.operations.get_physical_resource_reservation(
                reservation.physical_resource_lock_id
            )
            == reservation
            or persistence.delegations.get(self._identity.delegation_id) != delegation
            or persistence.ledger.get_relation(relation.id) != relation
            or relation.participants
            != sequential_run_computer_execution_relation_participants(
                move_id=move.id,
                intent_event_id=intent.intent_event_id,
                terminal_event_id=event.id,
            )
            or operation.provider_outcome != known.response.outcome
            or _matching_operation_events(
                persistence,
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
                operation_id=self._operation_id,
            )
            != (event,)
        ):
            raise SequentialMoveOutcomeUnknown("sequential computer T2 readback is uncertain.")
        relation_matches = persistence.ledger.list_relations_for_target_by_types(
            target_type="move",
            target_id=move.id,
            relation_types=(SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
            limit=2,
        )
        if relation_matches != (relation,):
            raise SequentialMoveOutcomeUnknown("sequential computer relation is uncertain.")
        for participant in relation.participants:
            if (
                persistence.ledger.list_relations_for_target_by_types(
                    target_type=participant.target_type.value,
                    target_id=participant.target_id,
                    relation_types=(SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
                    limit=2,
                )
                != relation_matches
            ):
                raise SequentialMoveOutcomeUnknown(
                    "sequential computer relation target is uncertain."
                )

    def acknowledge_terminal_commit(self, *, move, intent, terminal):
        """A proven terminal commit does not grant subsequent output delivery."""
        if (
            self._captured_terminal_event is None
            or self._captured_relation is None
            or terminal.terminal_event_ids != (self._captured_terminal_event.id,)
            or terminal.relation_id != self._captured_relation.id
            or intent.intent_event_id != self._captured_intent_event.id
            or self._captured_operation.payload["move_id"] != move.id
        ):
            raise SequentialMoveOutcomeUnknown("sequential computer T2 receipt is unavailable.")
        self._t2_confirmed = True

    def _quarantine_uncertain_provider_effect(self) -> None:
        """Attempt the one allowed post-effect durable quarantine; never retry."""

        try:
            transitioned_at = self._timestamp_now()
            with self._persistence.write("computer_effect_quarantine") as (_, scope, persistence):
                current = persistence.delegations.get(self._identity.delegation_id)
                if current is None:
                    raise ValueError
                if current.state is SequentialRunDelegationState.QUARANTINED:
                    return
                replacement = quarantine_sequential_run_delegation_outcome_unknown(
                    current,
                    expected_revision=current.revision,
                    operation_id=self._operation_id,
                    transitioned_at=transitioned_at,
                )
                persisted = persistence.delegations.compare_and_set(
                    scope=scope,
                    expected_revision=current.revision,
                    expected_state=current.state,
                    replacement=replacement,
                )
                if persisted != replacement:
                    raise ValueError
            with self._persistence.read("computer_quarantine_readback") as persistence:
                if persistence.delegations.get(self._identity.delegation_id) != replacement:
                    raise ValueError
        except BaseException:
            return


def _require_known_effect(
    effect: SequentialMoveEffect[Any],
    *,
    move: Move,
    intent: SequentialMoveIntentEvidence,
) -> KnownSequentialComputerEffect:
    if (
        type(effect) is not SequentialMoveEffect
        or effect.terminal_state is not MoveState.COMPLETED
        or type(effect.value) is not KnownSequentialComputerEffect
        or effect.value.move_id != move.id
        or effect.value.callback_ordinal != move.sequence
        or effect.value.intent_event_id != intent.intent_event_id
    ):
        raise ValueError("known sequential computer effect is invalid.")
    return effect.value


def _matching_operation_events(
    persistence: SequentialComputerPhaseParticipants,
    *,
    event_type: str,
    operation_id: str,
) -> tuple[Event, ...]:
    return tuple(
        event
        for event in persistence.ledger.list_events_by_type(
            event_types=(event_type,), operation_id=operation_id
        )
        if event.source == SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE
        and event.payload.get("operation_id") == operation_id
    )


def _require_timestamp(value: object) -> str:
    _timestamp_value(value)
    assert isinstance(value, str)
    return value


def _timestamp_value(value: object) -> datetime:
    if type(value) is not str:
        raise ValueError("computer T1 timestamp is invalid.")
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValueError("computer T1 timestamp is invalid.") from exc
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise ValueError("computer T1 timestamp is invalid.")
    return parsed


def _require_relation_targets_unused(
    persistence: SequentialComputerPhaseParticipants,
    *,
    relation_type: str,
    participants: tuple[Any, ...],
) -> None:
    for participant in participants:
        if persistence.ledger.list_relations_for_target_by_types(
            target_type=participant.target_type.value,
            target_id=participant.target_id,
            relation_types=(relation_type,),
            limit=1,
        ):
            raise ValueError("computer relation participant was already used.")


__all__ = ["KnownSequentialComputerEffect", "SequentialComputerMoveFacts"]
