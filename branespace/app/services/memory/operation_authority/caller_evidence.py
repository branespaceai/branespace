from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn

from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware_bindings import AgentRunMemoryAwareBinding
from branespace.kernel.domain.agents.memory_aware_primitives import (
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

if TYPE_CHECKING:
    from branespace.app.services.agent_runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )
    from branespace.app.services.plugin_runtime import ActivatedPluginManifestDigest

__all__: tuple[str, ...] = ()

_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON = "Memory profile-scoped caller unavailable."


class _MemoryProfileScopedCallerUnavailable(RuntimeError):
    """Fixed host-only failure for invalid profile-scoped caller evidence."""


class _ProfileScopedCallerEvidence:
    __slots__ = (
        "capability_name",
        "outer_prebinding",
        "role",
        "selection_snapshots",
        "selections",
    )

    def __init__(
        self,
        *,
        outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        selection_snapshots: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        role: str,
        capability_name: str,
    ) -> None:
        self.outer_prebinding = outer_prebinding
        self.selections = selections
        self.selection_snapshots = selection_snapshots
        self.role = role
        self.capability_name = capability_name

    def __repr__(self) -> str:
        return "<Memory profile-scoped caller evidence>"


def _build_caller_evidence(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    role: str,
    capability_name: str,
) -> _ProfileScopedCallerEvidence:
    try:
        _revalidate_outer_prebinding(outer_prebinding)
        snapshots = _selection_snapshots(
            selections=selections,
            capability_name=capability_name,
        )
        evidence = _ProfileScopedCallerEvidence(
            outer_prebinding=outer_prebinding,
            selections=selections,
            selection_snapshots=snapshots,
            role=role,
            capability_name=capability_name,
        )
        _revalidate_stored_caller_evidence(evidence)
        return evidence
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_caller_evidence(
    *,
    evidence: _ProfileScopedCallerEvidence,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
) -> None:
    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or outer_prebinding is not evidence.outer_prebinding
            or selections is not evidence.selections
        ):
            raise ValueError
        _revalidate_stored_caller_evidence(evidence)
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_stored_caller_evidence(evidence: _ProfileScopedCallerEvidence) -> None:
    try:
        if type(evidence) is not _ProfileScopedCallerEvidence:
            raise ValueError
        _revalidate_outer_prebinding(evidence.outer_prebinding)
        current_snapshots = _selection_snapshots(
            selections=evidence.selections,
            capability_name=evidence.capability_name,
        )
        if current_snapshots != evidence.selection_snapshots:
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_outer_prebinding(
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
) -> None:
    from branespace.app.services.agent_runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )

    if type(outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding:
        raise _unavailable()
    try:
        outer_prebinding._revalidate_currentness()
    except Exception:
        raise _unavailable() from None


def _selection_snapshots(
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    capability_name: str,
) -> tuple[_MemoryRecallPrebindingSelection, ...] | tuple[_MemoryObservePrebindingSelection, ...]:
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
        _snapshot_prebinding_selection,
    )

    selection_type: type[_MemoryRecallPrebindingSelection] | type[_MemoryObservePrebindingSelection]
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        selection_type = _MemoryRecallPrebindingSelection
        minimum = AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS
        maximum = AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
    elif capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
        selection_type = _MemoryObservePrebindingSelection
        minimum = AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS
        maximum = AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    else:
        raise ValueError
    if (
        type(selections) is not tuple
        or not minimum <= len(selections) <= maximum
        or any(type(selection) is not selection_type for selection in selections)
    ):
        raise ValueError
    if tuple(selection.participant_ordinal for selection in selections) != tuple(
        range(len(selections))
    ) or len({selection.provider_id for selection in selections}) != len(selections):
        raise ValueError
    return tuple(_snapshot_prebinding_selection(selection) for selection in selections)


def _validate_admission_plan(
    *,
    evidence: _ProfileScopedCallerEvidence,
    caller_activation: ActivatedPluginManifestDigest,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> None:
    from branespace.app.services.memory.operation_coordination.plans.models import (
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )

    try:
        if type(evidence) is not _ProfileScopedCallerEvidence:
            raise ValueError
        if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME:
            plan_type = PreparedMemoryRecallPlan
            participant_type = PreparedMemoryRecallParticipant
        elif evidence.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
            plan_type = PreparedMemoryObservePlan
            participant_type = PreparedMemoryObserveParticipant
        else:
            raise ValueError
        if type(plan) is not plan_type or plan.caller_activation is not caller_activation:
            raise ValueError
        plan.__post_init__()
        evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
        current_snapshots = _selection_snapshots(
            selections=evidence.selections,
            capability_name=evidence.capability_name,
        )
        if current_snapshots != evidence.selection_snapshots or len(plan.participants) != len(
            evidence.selection_snapshots
        ):
            raise ValueError
        for participant, snapshot in zip(
            plan.participants,
            evidence.selection_snapshots,
            strict=True,
        ):
            if type(participant) is not participant_type:
                raise ValueError
            participant.__post_init__()
            if (
                participant.caller_activation is not caller_activation
                or not _prepared_selection_matches_prebinding(
                    participant=participant,
                    snapshot=snapshot,
                    capability_name=evidence.capability_name,
                )
            ):
                raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _validate_final_plan(
    *,
    evidence: _ProfileScopedCallerEvidence,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> None:
    from branespace.app.services.memory.operation_coordination.plans.models import (
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )

    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        ):
            raise ValueError
        _revalidate_outer_prebinding(evidence.outer_prebinding)
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            authority_scope,
            binding,
        )
        if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME:
            plan_type = PreparedMemoryRecallPlan
            participant_type = PreparedMemoryRecallParticipant
            binding_field = "memory_recall_providers"
            authority_field = "memory_recall_authority_scopes"
        elif evidence.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
            plan_type = PreparedMemoryObservePlan
            participant_type = PreparedMemoryObserveParticipant
            binding_field = "memory_observe_providers"
            authority_field = "memory_observe_authority_scopes"
        else:
            raise ValueError
        if type(plan) is not plan_type:
            raise ValueError
        plan.__post_init__()
        evidence.outer_prebinding._revalidate_memory_plan_caller_activation(plan.caller_activation)
        evidence.outer_prebinding._revalidate_outer_binding_roles(binding)
        if len(plan.participants) != len(evidence.selection_snapshots):
            raise ValueError
        for participant, snapshot in zip(
            plan.participants,
            evidence.selection_snapshots,
            strict=True,
        ):
            if type(participant) is not participant_type:
                raise ValueError
            participant.__post_init__()
            if (
                participant.caller_activation is not plan.caller_activation
                or not _prepared_selection_matches_prebinding(
                    participant=participant,
                    snapshot=snapshot,
                    capability_name=evidence.capability_name,
                )
            ):
                raise ValueError
        expected_binding_entries = tuple(
            {
                "role": evidence.role,
                "binding": participant.binding.payload,
                "binding_digest": participant.binding.digest,
                "authority_scope_schema_id": participant.authority_scope.schema_id,
                "authority_scope_digest": participant.authority_scope.digest,
            }
            for participant in plan.participants
        )
        if tuple(binding.payload[binding_field]) != expected_binding_entries:
            raise ValueError
        expected_authority_entries = tuple(
            {
                "role": evidence.role,
                "participant_ordinal": participant.selection.participant_ordinal,
                "participant_required": participant.selection.participant_required,
                "authority_scope_schema_id": participant.authority_scope.schema_id,
                "authority_scope": participant.authority_scope.payload,
            }
            for participant in plan.participants
        )
        if tuple(authority_scope.payload[authority_field]) != expected_authority_entries:
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _prepared_selection_matches_prebinding(
    *,
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    snapshot: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    capability_name: str,
) -> bool:
    selection = participant.selection
    common_matches = (
        selection.provider_id == snapshot.provider_id
        and selection.participant_ordinal == snapshot.participant_ordinal
        and selection.participant_required is snapshot.participant_required
        and selection.memory_scope == snapshot.memory_scope
        and selection.recipient == snapshot.recipient
        and selection.downstream_flow == snapshot.downstream_flow
        and selection.policy == snapshot.policy
        and selection.limits == snapshot.limits
        and selection.dependency.dependency_id == snapshot.dependency_id
    )
    if not common_matches:
        return False
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        return True
    retention = selection.dependency.retention_inference
    expected_retention = snapshot.retention_inference
    if retention is None or expected_retention is None:
        return retention is expected_retention
    return (
        type(retention) is type(expected_retention)
        and retention == expected_retention
        and retention.payload == expected_retention.payload
        and retention.digest == expected_retention.digest
    )


def _unavailable() -> _MemoryProfileScopedCallerUnavailable:
    return _MemoryProfileScopedCallerUnavailable(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)


def _raise_admission_failure(error: BaseException) -> NoReturn:
    if isinstance(error, _MemoryProfileScopedCallerUnavailable):
        raise error
    if isinstance(error, Exception):
        raise _unavailable() from None
    raise error
