"""Closed transport seams for ADR-123 sequential agent-run HTTP routes.

The protocols in this module deliberately receive authenticated authority,
Origin, idempotency, and presenter selectors as separate arguments.  None of
those header values is smuggled into a request body or a durable domain DTO.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunApprovalDecisionResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
)

_MEMORY_SCOPE_ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$", re.ASCII)


def validate_memory_scope_id(value: object) -> str:
    """Reproduce the exact established ``MemoryScopeProfile`` identity grammar."""

    if type(value) is not str or _MEMORY_SCOPE_ID.fullmatch(value) is None:
        raise ValueError("memory_scope_id is invalid.")
    try:
        byte_count = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError("memory_scope_id is invalid.") from None
    if byte_count > 255:
        raise ValueError("memory_scope_id is invalid.")
    return value


class SequentialRunChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunChallengePreparationProjection:
    state: SequentialRunChallengePreparationState
    prepare_result: SequentialRunPrepareResult | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunChallengePreparationState:
            raise TypeError("sequential challenge preparation state is invalid.")
        if self.state is SequentialRunChallengePreparationState.PREPARED:
            valid = type(self.prepare_result) is SequentialRunPrepareResult
        else:
            valid = self.prepare_result is None
        if not valid:
            raise ValueError("sequential challenge preparation projection is invalid.")

    def __repr__(self) -> str:
        return f"<SequentialRunChallengePreparationProjection state={self.state.value}>"


class SequentialRunResponseConstructionChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    CLEANUP_REQUIRED = "cleanup_required"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionChallengePreparationProjection:
    """Exact selected-v2 preparation projection; never carries private custody."""

    state: SequentialRunResponseConstructionChallengePreparationState
    prepare_result: SequentialRunResponseConstructionPrepareResult | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunResponseConstructionChallengePreparationState:
            raise TypeError("response-construction challenge preparation state is invalid.")
        prepared = self.state is SequentialRunResponseConstructionChallengePreparationState.PREPARED
        if prepared != (
            type(self.prepare_result) is SequentialRunResponseConstructionPrepareResult
        ):
            raise ValueError("response-construction challenge preparation projection is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunResponseConstructionChallengePreparationProjection "
            f"state={self.state.value}>"
        )


class SequentialHttpResponseConstructionTransport(Protocol):
    """Already-canonical one-attempt selected-v2 HTTP transport payload."""

    @property
    def status_code(self) -> int: ...

    @property
    def body(self) -> bytes: ...

    @property
    def content_type(self) -> str: ...

    @property
    def cache_control(self) -> str: ...


class SequentialHttpResponseConstructionHandoff(Protocol):
    """Opaque route-facing custody consumed exactly once by ``take``."""

    def take(self) -> SequentialHttpResponseConstructionTransport: ...


@dataclass(frozen=True, slots=True)
class SequentialRunModelOptionProjection:
    model_provider_id: str
    model_id: str
    model_provider_class: str
    model_data_egress_class: str
    model_advice: dict[str, int | str | bool | None] | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class SequentialRunMemoryBoundOptionProjection:
    memory_recall_provider_id: str
    memory_observe_provider_id: str
    memory_plugin_id: str
    memory_scope_id: str

    def __post_init__(self) -> None:
        validate_memory_scope_id(self.memory_scope_id)


@dataclass(frozen=True, slots=True)
class SequentialRunComputerOptionProjection:
    computer_selection_id: str
    resource_reference: str
    descriptor: ComputerResourceDescriptor


@dataclass(frozen=True, slots=True)
class SequentialRunCompositionOptionsProjection:
    execution_profile: str
    host_generation_id: str
    agent_provider_id: str
    model_options: tuple[SequentialRunModelOptionProjection, ...]
    memory_disabled_available: bool
    memory_bound_options: tuple[SequentialRunMemoryBoundOptionProjection, ...]
    computer_options: tuple[SequentialRunComputerOptionProjection, ...]


class SequentialComputerOperationApprovalQueryState(StrEnum):
    PENDING = "pending"
    NONE = "none"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerOperationApprovalQueryProjection:
    state: SequentialComputerOperationApprovalQueryState
    approval_id: str | None
    packet_payload: Mapping[str, Any] | None
    computer_contract_id: str | None = None
    folder: str | None = None
    can_remember_for_request: bool = False

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialComputerOperationApprovalQueryState:
            raise TypeError("computer-operation approval query state is invalid.")
        pending = self.state is SequentialComputerOperationApprovalQueryState.PENDING
        if (
            type(self.can_remember_for_request) is not bool
            or (self.can_remember_for_request and not pending)
            or (self.folder is not None and not self.can_remember_for_request)
        ):
            raise ValueError("computer-operation approval scope is invalid.")
        if pending != (
            type(self.approval_id) is str
            and isinstance(self.packet_payload, Mapping)
            and type(self.computer_contract_id) is str
        ):
            raise ValueError("computer-operation approval query projection is invalid.")
        if not pending and any(
            value is not None
            for value in (
                self.approval_id,
                self.packet_payload,
                self.computer_contract_id,
                self.folder,
            )
        ):
            raise ValueError("non-pending approval query exposes packet material.")

    def __repr__(self) -> str:
        return f"<SequentialComputerOperationApprovalQueryProjection state={self.state.value}>"


class SequentialComputerOperationApprovalDecisionState(StrEnum):
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    ALREADY_DECIDED = "already_decided"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True)
class SequentialComputerOperationApprovalDecisionProjection:
    approval_id: str
    state: SequentialComputerOperationApprovalDecisionState

    def __post_init__(self) -> None:
        if (
            type(self.approval_id) is not str
            or type(self.state) is not SequentialComputerOperationApprovalDecisionState
        ):
            raise TypeError("computer-operation approval decision projection is invalid.")


class ProfileAwareAgentRunInspectionKind(StrEnum):
    LEGACY = "legacy"
    SEQUENTIAL = "sequential"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class ProfileAwareAgentRunInspectionProjection:
    """Transport-neutral dispatch result without inventing a wire envelope.

    A sequential projection carries the exact ADR-123 inspection payload.
    Legacy and dispatcher projections carry only their established sanitized
    payload.  The HTTP adapter selects one response schema from this union.
    """

    profile_kind: ProfileAwareAgentRunInspectionKind
    execution_profile: str | None
    sequential_payload: Mapping[str, Any] | None
    legacy_payload: Mapping[str, Any] | None

    def __post_init__(self) -> None:
        if type(self.profile_kind) is not ProfileAwareAgentRunInspectionKind:
            raise TypeError("profile-aware inspection kind is invalid.")
        if self.profile_kind is ProfileAwareAgentRunInspectionKind.SEQUENTIAL:
            valid = (
                type(self.execution_profile) is str
                and isinstance(self.sequential_payload, Mapping)
                and self.legacy_payload is None
            )
        else:
            valid = self.sequential_payload is None and isinstance(self.legacy_payload, Mapping)
        if not valid:
            raise ValueError("profile-aware inspection projection is invalid.")

    def __repr__(self) -> str:
        return f"<ProfileAwareAgentRunInspectionProjection kind={self.profile_kind.value}>"


class SequentialAgentRunsHttpEndpoint(Protocol):
    """One exact route-facing seam; implementations retain all live custody."""

    async def composition_options(
        self,
        *,
        authority_scope: str,
        agent_provider_id: str,
        memory_scope_candidates: tuple[tuple[str, str, str], ...],
        exact_model_provider_id: str | None = None,
        exact_model_id: str | None = None,
        include_model_advice: bool = False,
    ) -> SequentialRunCompositionOptionsProjection | None: ...

    async def prepare_challenge(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        prepare_request_payload: Mapping[str, Any],
    ) -> SequentialRunChallengePreparationProjection: ...

    async def prepare_response_construction_challenge(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        prepare_request_payload: Mapping[str, Any],
    ) -> SequentialRunResponseConstructionChallengePreparationProjection: ...

    async def decide_initial_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialRunApprovalDecisionResult: ...

    async def decide_response_construction_initial_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialRunApprovalDecisionResult: ...

    async def start(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult: ...

    async def start_response_construction(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        challenge_packet_payload: Mapping[str, Any],
    ) -> SequentialHttpResponseConstructionHandoff: ...

    async def pending_computer_operation_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str | None,
        challenge_id: str,
        presenter_session_id: str,
    ) -> SequentialComputerOperationApprovalQueryProjection: ...

    async def decide_computer_operation_approval(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        challenge_id: str,
        approval_id: str,
        decision_payload: Mapping[str, Any],
    ) -> SequentialComputerOperationApprovalDecisionProjection: ...

    async def cancel(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        job_id: str,
        cancel_request_payload: Mapping[str, Any],
    ) -> AgentRunSequentialCommandResult: ...

    async def inspect(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> ProfileAwareAgentRunInspectionProjection: ...


__all__ = (
    "ProfileAwareAgentRunInspectionKind",
    "ProfileAwareAgentRunInspectionProjection",
    "SequentialAgentRunsHttpEndpoint",
    "SequentialHttpResponseConstructionHandoff",
    "SequentialHttpResponseConstructionTransport",
    "SequentialComputerOperationApprovalDecisionProjection",
    "SequentialComputerOperationApprovalDecisionState",
    "SequentialComputerOperationApprovalQueryProjection",
    "SequentialComputerOperationApprovalQueryState",
    "SequentialRunChallengePreparationProjection",
    "SequentialRunChallengePreparationState",
    "SequentialRunResponseConstructionChallengePreparationProjection",
    "SequentialRunResponseConstructionChallengePreparationState",
    "SequentialRunCompositionOptionsProjection",
    "SequentialRunComputerOptionProjection",
    "SequentialRunMemoryBoundOptionProjection",
    "SequentialRunModelOptionProjection",
    "validate_memory_scope_id",
)
