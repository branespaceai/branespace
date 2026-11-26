"""Closed application-layer types for ADR-123 just-in-time agent Moves."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_move_metadata_payload,
)
from branespace.kernel.domain.extensions.runtime import Job, Move, MoveState, Run
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_MOVE_METADATA_SCHEMA_ID,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
    validate_acquisition_move_metadata,
)
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.native_start import FunctionToolNativeStartCommand

SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE = "agent.run.memory_recall.v1"
SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE = "agent.run.model_inference.v1"
SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE = "agent.run.computer_execution.v1"
SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE = "agent.run.image_generation.v1"
SEQUENTIAL_WEB_SEARCH_MOVE_TYPE = "agent.run.web_search.v1"

SEQUENTIAL_MOVE_LIFECYCLE_UNAVAILABLE_REASON = "sequential agent Move lifecycle is unavailable."
SEQUENTIAL_MOVE_OUTCOME_UNKNOWN_REASON = "sequential agent Move outcome is unknown."


class SequentialMoveRole(StrEnum):
    """The closed callback roles owned by this lifecycle slice."""

    MEMORY_RECALL = "memory_recall"
    MODEL_INFERENCE = "model_inference"
    COMPUTER_EXECUTION = "computer_execution"
    COMPUTER_ARTIFACT_ACQUISITION = "computer_artifact_acquisition"
    IMAGE_GENERATION = "image_generation"
    WEB_SEARCH = "web_search"
    TOOL_INVOCATION = "tool_invocation"

    @property
    def move_type(self) -> str:
        if self is SequentialMoveRole.MEMORY_RECALL:
            return SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE
        if self is SequentialMoveRole.MODEL_INFERENCE:
            return SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        if self is SequentialMoveRole.COMPUTER_EXECUTION:
            return SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
        if self is SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION:
            return COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE
        if self is SequentialMoveRole.IMAGE_GENERATION:
            return SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE
        if self is SequentialMoveRole.WEB_SEARCH:
            return SEQUENTIAL_WEB_SEARCH_MOVE_TYPE
        if self is SequentialMoveRole.TOOL_INVOCATION:
            return TOOL_INVOCATION_MOVE_TYPE
        raise ValueError("sequential Move role is unsupported.")


def validate_retained_move_metadata_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if payload.get("schema_id") == ACQUISITION_MOVE_METADATA_SCHEMA_ID:
        return validate_acquisition_move_metadata(payload)
    return validate_agent_run_sequential_move_metadata_payload(payload)


class SequentialMoveLifecycleError(RuntimeError):
    """Base class for safe lifecycle-boundary failures."""


class SequentialMoveLifecycleUnavailable(SequentialMoveLifecycleError):
    """The callback was rejected with no uncertain lifecycle claim."""


class SequentialMoveOutcomeUnknown(SequentialMoveLifecycleError):
    """A mutation, effect, or strict readback cannot be classified safely."""


@dataclass(frozen=True, slots=True)
class SequentialMoveIntentEvidence:
    """Content-free identifiers written atomically with one running Move."""

    role: SequentialMoveRole
    intent_event_id: str
    supporting_event_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", _validate_role(self.role))
        object.__setattr__(
            self,
            "intent_event_id",
            _require_non_empty("intent_event_id", self.intent_event_id),
        )
        supporting = tuple(
            _require_non_empty("supporting_event_id", event_id)
            for event_id in self.supporting_event_ids
        )
        expected_count = 1 if self.role is SequentialMoveRole.MODEL_INFERENCE else 0
        if len(supporting) != expected_count:
            raise ValueError("sequential Move intent evidence has invalid cardinality.")
        if len({self.intent_event_id, *supporting}) != len(supporting) + 1:
            raise ValueError("sequential Move intent evidence ids must be unique.")
        object.__setattr__(self, "supporting_event_ids", supporting)

    @property
    def event_ids(self) -> tuple[str, ...]:
        return (*self.supporting_event_ids, self.intent_event_id)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMoveEffect[ValueT]:
    """One known role effect result; its value remains process-local."""

    terminal_state: MoveState
    value: ValueT = field(repr=False)

    def __post_init__(self) -> None:
        if self.terminal_state not in {MoveState.COMPLETED, MoveState.FAILED}:
            raise ValueError("sequential Move effect must be completed or failed.")

    @property
    def fatal(self) -> bool:
        return self.terminal_state is MoveState.FAILED


@dataclass(frozen=True, slots=True)
class SequentialMoveTerminalEvidence:
    """Content-free role facts written atomically with one terminal Move."""

    role: SequentialMoveRole
    terminal_event_ids: tuple[str, ...]
    relation_id: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", _validate_role(self.role))
        terminal_ids = tuple(
            _require_non_empty("terminal_event_id", event_id)
            for event_id in self.terminal_event_ids
        )
        maximum_count = 2 if self.role is SequentialMoveRole.MODEL_INFERENCE else 1
        if len(terminal_ids) > maximum_count or len(set(terminal_ids)) != len(terminal_ids):
            raise ValueError("sequential Move terminal evidence has invalid cardinality.")
        if self.relation_id is not None:
            object.__setattr__(
                self,
                "relation_id",
                _require_non_empty("relation_id", self.relation_id),
            )
        object.__setattr__(self, "terminal_event_ids", terminal_ids)


@dataclass(frozen=True, slots=True)
class SequentialMoveRecord:
    """Process-local content-free custody for one strictly read Move."""

    callback_ordinal: int
    role: SequentialMoveRole
    move: Move
    intent: SequentialMoveIntentEvidence
    terminal: SequentialMoveTerminalEvidence | None = None

    def __post_init__(self) -> None:
        if type(self.callback_ordinal) is not int or self.callback_ordinal < 1:
            raise ValueError("callback_ordinal must be a positive integer.")
        object.__setattr__(self, "role", _validate_role(self.role))
        if type(self.move) is not Move or self.move.sequence != self.callback_ordinal:
            raise ValueError("sequential Move record does not match its callback ordinal.")
        if self.move.move_type != self.role.move_type or self.intent.role is not self.role:
            raise ValueError("sequential Move record role does not match its evidence.")
        if self.terminal is None:
            if self.move.state is not MoveState.RUNNING:
                raise ValueError("unterminated sequential Move record must be running.")
        else:
            if self.terminal.role is not self.role or self.move.state not in {
                MoveState.COMPLETED,
                MoveState.FAILED,
            }:
                raise ValueError("terminal sequential Move record is inconsistent.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialMoveCallbackResult[ValueT]:
    """Strictly read callback result returned to a role-specific adapter."""

    callback_ordinal: int
    role: SequentialMoveRole
    move: Move
    intent: SequentialMoveIntentEvidence
    terminal: SequentialMoveTerminalEvidence
    value: ValueT = field(repr=False)

    @property
    def fatal(self) -> bool:
        return self.move.state is MoveState.FAILED


@dataclass(frozen=True, slots=True)
class SequentialMoveLifecycleSnapshot:
    """Frozen, content-free process-local callback custody."""

    callback_attempt_count: int
    callback_return_count: int
    records: tuple[SequentialMoveRecord, ...]
    poisoned: bool
    outcome_unknown: bool
    cancellation_revoked: bool

    @property
    def completed_move_count(self) -> int:
        return sum(record.move.state is MoveState.COMPLETED for record in self.records)

    @property
    def active_move(self) -> Move | None:
        active = tuple(
            record.move for record in self.records if record.move.state is MoveState.RUNNING
        )
        return active[0] if len(active) == 1 else None

    @property
    def failed_tail(self) -> Move | None:
        failed = tuple(
            record.move for record in self.records if record.move.state is MoveState.FAILED
        )
        return failed[0] if len(failed) == 1 else None


class SequentialMoveSessionPredicate(Protocol):
    """Profile-specific session/cancellation fence implemented by the coordinator."""

    def require_callback_admission_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        storage_phase: RunStoragePhase,
    ) -> int: ...

    def accept_callback_settlement(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move: Move,
    ) -> bool: ...


class SequentialMemoryRecallMoveFacts(Protocol):
    """Exact Memory fact/relation adapter; it owns no effect dispatch."""

    def bind_admission_revision(self, revision: int) -> Mapping[str, Any]: ...

    def acknowledge_intent_commit(
        self, *, move: Move, intent: SequentialMoveIntentEvidence
    ) -> None: ...

    def append_memory_recall_intent_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence: ...

    def require_memory_recall_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_memory_recall_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_memory_recall_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialModelInferenceMoveFacts(Protocol):
    """Exact model fact/relation adapter; it owns no provider selection."""

    def append_model_inference_intent_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence: ...

    def require_model_inference_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_model_inference_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_model_inference_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialComputerExecutionMoveFacts(Protocol):
    """Exact computer fact/relation adapter; it owns no resource execution."""

    def acknowledge_intent_commit(
        self, *, move: Move, intent: SequentialMoveIntentEvidence
    ) -> None: ...

    def acknowledge_terminal_commit(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...

    def append_computer_execution_intent_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence: ...

    def require_computer_execution_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_computer_execution_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_computer_execution_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialImageGenerationMoveFacts(Protocol):
    """Exact image-generation fact adapter; it owns no provider dispatch."""

    def bind_admission_revision(self, revision: int) -> Mapping[str, Any]: ...

    def prepare_native_move(
        self,
        *,
        history: CoreHistoryAdmission,
        job: Job,
        run: Run,
        prefix: tuple[Move, ...],
        actor_id: str,
        move_metadata: Mapping[str, Any],
    ) -> FunctionToolNativeStartCommand: ...

    def start_native_move_in_current_transaction(
        self,
        *,
        command: FunctionToolNativeStartCommand,
        storage_phase: RunStoragePhase,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> tuple[Move, SequentialMoveIntentEvidence]: ...

    def require_image_generation_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_image_generation_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_image_generation_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialWebSearchMoveFacts(Protocol):
    """Exact web-search fact adapter; it owns no provider dispatch."""

    def bind_admission_revision(self, revision: int) -> Mapping[str, Any]: ...

    def prepare_native_move(
        self,
        *,
        history: CoreHistoryAdmission,
        job: Job,
        run: Run,
        prefix: tuple[Move, ...],
        actor_id: str,
        move_metadata: Mapping[str, Any],
    ) -> FunctionToolNativeStartCommand: ...

    def start_native_move_in_current_transaction(
        self,
        *,
        command: FunctionToolNativeStartCommand,
        storage_phase: RunStoragePhase,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> tuple[Move, SequentialMoveIntentEvidence]: ...

    def require_web_search_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_web_search_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_web_search_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialComputerArtifactAcquisitionMoveFacts(Protocol):
    """Exact computer-artifact acquisition fact adapter; it owns no provider dispatch."""

    def acknowledge_terminal_commit(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...

    def append_computer_artifact_acquisition_intent_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence: ...

    def require_computer_artifact_acquisition_intent_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
    ) -> None: ...

    def append_computer_artifact_acquisition_terminal_in_current_transaction(
        self,
        *,
        storage_phase: RunStoragePhase,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
    ) -> SequentialMoveTerminalEvidence: ...

    def require_computer_artifact_acquisition_terminal_readback(
        self,
        *,
        storage_phase: RunStoragePhase,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
    ) -> None: ...


class SequentialMemoryRecallExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


class SequentialModelInferenceExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


class SequentialComputerExecutionExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


class SequentialImageGenerationExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


class SequentialWebSearchExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


class SequentialComputerArtifactAcquisitionExecutor[ValueT](Protocol):
    def __call__(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[ValueT]: ...


def _validate_role(value: SequentialMoveRole) -> SequentialMoveRole:
    if type(value) is not SequentialMoveRole:
        raise TypeError("role must be a SequentialMoveRole.")
    return value


def _require_non_empty(field_name: str, value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")
    return value
