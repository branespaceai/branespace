from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.memory_operations.dtos import (
    MemoryOperationProfileValidationError,
    validate_memory_operation_profile_id,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
)

MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION = 1


class MemoryAwareAgentRunProfileValidationError(ValueError):
    """Raised when a surface-supplied Memory-aware profile plan is invalid."""


@dataclass(frozen=True, slots=True)
class _MemoryAwareAgentRunMemorySelection:
    """Shared validation for one role-distinct Memory selection."""

    provider_id: str
    memory_scope_id: str
    required: bool = True

    def __post_init__(self) -> None:
        try:
            validate_memory_operation_profile_id("provider_id", self.provider_id)
            validate_memory_operation_profile_id(
                "memory_scope_id",
                self.memory_scope_id,
            )
        except MemoryOperationProfileValidationError:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile selection is invalid."
            ) from None
        if type(self.required) is not bool:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile selection is invalid."
            )


@dataclass(frozen=True, slots=True)
class AgentRunMemoryRecallSelection(_MemoryAwareAgentRunMemorySelection):
    """One ordered, content-free Memory Recall provider selection."""


@dataclass(frozen=True, slots=True)
class AgentRunMemoryObserveSelection(_MemoryAwareAgentRunMemorySelection):
    """One ordered, content-free Memory Observe provider selection."""


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunProfilePlan:
    """Closed surface plan; tuple order supplies participant ordinals."""

    recall: tuple[AgentRunMemoryRecallSelection, ...] = ()
    observe: tuple[AgentRunMemoryObserveSelection, ...] = ()
    schema_version: int = MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != MEMORY_AWARE_AGENT_RUN_PROFILE_PLAN_SCHEMA_VERSION
            or type(self.recall) is not tuple
            or type(self.observe) is not tuple
            or len(self.recall) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
            or len(self.observe) > AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
            or any(
                type(selection) is not AgentRunMemoryRecallSelection for selection in self.recall
            )
            or any(
                type(selection) is not AgentRunMemoryObserveSelection for selection in self.observe
            )
        ):
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile plan is invalid."
            )
        try:
            for selection in (*self.recall, *self.observe):
                selection.__post_init__()
            if len({selection.provider_id for selection in self.recall}) != len(self.recall):
                raise MemoryAwareAgentRunProfileValidationError
            if len({selection.provider_id for selection in self.observe}) != len(self.observe):
                raise MemoryAwareAgentRunProfileValidationError
        except MemoryAwareAgentRunProfileValidationError, TypeError:
            raise MemoryAwareAgentRunProfileValidationError(
                "Memory-aware agent profile plan is invalid."
            ) from None
