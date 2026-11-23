"""Logical metadata rows crossing Core storage's Run-inspection boundary."""

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, MoveState, Run
from branespace.kernel.domain.substrate.branes import Relation
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.tools.invocations import ToolInvocationRecord


@dataclass(frozen=True, slots=True, repr=False)
class ProfileRunLink:
    """A query candidate, not proof of canonical lineage or disclosure authority."""

    turn_id: str
    job_id: str
    run_id: str


class ProfileHistoryReader(Protocol):
    """Bounded local debugger candidates inside the caller's coherent session.

    Consumers prove canonical Profile/Run lineage and private ownership before
    disclosure. A candidate or early command link grants no execution authority.
    """

    def recent_runs(
        self, *, preset_id: str, authority_scope: str, limit: int = 20
    ) -> tuple[ProfileRunLink, ...]: ...

    def for_model_move(
        self, *, preset_id: str, move_id: str, authority_scope: str
    ) -> ProfileRunLink | None: ...


@dataclass(frozen=True, slots=True)
class SequentialMoveFactRows:
    move: Move
    events: tuple[Event, ...]
    relations: tuple[Relation, ...]
    prior_recall_move: Move | None
    prior_computer_move_count: int
    computer_operation: SequentialRunComputerOperationRecord | None = None
    computer_reservation_identity: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolReceiptRows:
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    root_events: tuple[Event, ...]
    invocations: tuple[ToolInvocationRecord, ...]
    approvals: tuple[ToolOperationApproval, ...]
    rejections: tuple[Event, ...]
    source_models: tuple[SequentialMoveFactRows, ...]
    invocation_events: tuple[Event, ...]
    app_dispatches: tuple[Event, ...] = ()


class FunctionToolRunReadError(RuntimeError):
    """The snapshot could not be read; no raw persistence details are public."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolMoveRows:
    move: Move
    runtime_events: tuple[Event, ...]
    role: SequentialMoveFactRows | None
    tool: ToolInvocationRecord | None


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolRunRows:
    receipts: FunctionToolReceiptRows
    turn: FunctionToolTurnRows | None
    move_count: int
    completed_count: int
    completed_computer_count: int
    running_computer_count: int
    move_state_counts: tuple[tuple[str, MoveState, int], ...]
    page: tuple[FunctionToolMoveRows, ...]
    tail: FunctionToolMoveRows | None
    next_after_sequence: int | None
    job_state_events: tuple[Event, ...]
    run_state_events: tuple[Event, ...]
    success_events: tuple[Event, ...]
    closure_events: tuple[Event, ...]


@dataclass(frozen=True, slots=True)
class SequentialInspectionRows:
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    observed_total: int
    completed_prefix_count: int
    completed_computer_count: int
    running_computer_count: int
    page: tuple[SequentialMoveFactRows, ...]
    tail: SequentialMoveFactRows | None
    next_after_sequence: int | None
    success_events: tuple[Event, ...]
    closure_events: tuple[Event, ...]
    observation_claim_events: tuple[Event, ...]
    observation_terminal_events: tuple[Event, ...]
    observation_memory_events: tuple[Event, ...]
    outer_shape_valid: bool
    resource_quarantined: bool
    pending_computer_approval_id: str | None
    pending_computer_approval_state: str | None
    pending_computer_approval_worker_generation_id: str | None
    pending_computer_approval_presenter_session_id: str | None


@dataclass(frozen=True, slots=True)
class SequentialHttpStartMetadataRows:
    """Challenge root, bounded lifecycle lookup, and optional exact lifecycle."""

    challenge: SequentialRunSupervisedChallenge | None
    correlated_job_ids: tuple[str, ...]
    inspection: SequentialInspectionRows | None


@dataclass(frozen=True, slots=True)
class SequentialInspectionVocabulary:
    memory_move_type: str
    memory_recall_capability_name: str
    model_move_type: str
    computer_move_type: str
    image_generation_move_type: str
    web_search_move_type: str
    memory_intent_event_type: str
    memory_outcome_event_type: str
    model_selection_event_type: str
    model_intent_event_type: str
    model_started_event_type: str
    model_terminal_event_types: tuple[str, ...]
    computer_intent_event_type: str
    computer_terminal_event_type: str
    native_tool_intent_event_type: str
    invocation_trace_event_type: str
    memory_relation_type: str
    model_relation_type: str
    computer_relation_type: str
    native_tool_relation_type: str
    failure_closure_event_type: str
    cancellation_closure_event_type: str
    observation_claim_event_type: str
    observation_terminal_event_type: str

    def __post_init__(self) -> None:
        values = (
            self.memory_move_type,
            self.memory_recall_capability_name,
            self.model_move_type,
            self.computer_move_type,
            self.image_generation_move_type,
            self.web_search_move_type,
            self.memory_intent_event_type,
            self.memory_outcome_event_type,
            self.model_selection_event_type,
            self.model_intent_event_type,
            self.model_started_event_type,
            *self.model_terminal_event_types,
            self.computer_intent_event_type,
            self.computer_terminal_event_type,
            self.native_tool_intent_event_type,
            self.invocation_trace_event_type,
            self.memory_relation_type,
            self.model_relation_type,
            self.computer_relation_type,
            self.native_tool_relation_type,
            self.failure_closure_event_type,
            self.cancellation_closure_event_type,
            self.observation_claim_event_type,
            self.observation_terminal_event_type,
        )
        if not self.model_terminal_event_types or any(
            type(value) is not str or not value or value != value.strip() for value in values
        ):
            raise ValueError("sequential inspection vocabulary is invalid.")


class SequentialDiagnosticReader(Protocol):
    """Bounded failed-model tail facts in the caller's coherent snapshot.

    Aggregate shape and outer cardinality are checked without materializing the
    complete Move prefix. The caller validates the returned terminal lineage;
    these facts alone confer no private-resource disclosure authority.
    """

    def read_failed_model_tail(
        self, *, job_id: str, vocabulary: SequentialInspectionVocabulary
    ) -> SequentialInspectionRows | None: ...
