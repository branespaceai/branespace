from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING, NoReturn

from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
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
    from branespace.app.services.agents.runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
        _SequentialMemoryProfileCallerConstructionPairCustody,
    )
    from branespace.app.services.extensions.runtime import ActivatedPluginManifestDigest
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )

__all__: tuple[str, ...] = ()

_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON = "Memory profile-scoped caller unavailable."


class _MemoryProfileScopedCallerUnavailable(RuntimeError):
    """Fixed host-only failure for invalid profile-scoped caller evidence."""


class _ProfileScopedCallerEvidence:
    __slots__ = (
        "capability_name",
        "construction_pair_custody",
        "outer_prebinding",
        "profile",
        "role",
        "selection_snapshots",
        "selections",
    )

    def __init__(
        self,
        *,
        outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
        | _AgentRunSequentialMemoryOuterPrebinding,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        selection_snapshots: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        role: str,
        capability_name: str,
        profile: str,
        construction_pair_custody: _SequentialMemoryProfileCallerConstructionPairCustody
        | None = None,
    ) -> None:
        self.outer_prebinding = outer_prebinding
        self.selections = selections
        self.selection_snapshots = selection_snapshots
        self.role = role
        self.capability_name = capability_name
        self.profile = profile
        self.construction_pair_custody = construction_pair_custody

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
        from branespace.app.services.agents.runs.memory_aware.bindings import (
            _AgentRunMemoryAwareOuterPrebinding,
        )

        if type(outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding:
            raise ValueError
        outer_prebinding._revalidate_currentness()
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
            profile="memory_aware",
            construction_pair_custody=None,
        )
        _revalidate_stored_caller_evidence(evidence)
        return evidence
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _build_sequential_caller_evidence(
    *,
    outer_prebinding: _AgentRunSequentialMemoryOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    role: str,
    capability_name: str,
    construction_pair_custody: _SequentialMemoryProfileCallerConstructionPairCustody,
    runtime_observation=None,
) -> _ProfileScopedCallerEvidence:
    try:
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _AgentRunSequentialMemoryOuterPrebinding,
        )

        if type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding:
            raise ValueError
        outer_prebinding._revalidate_currentness(runtime_observation=runtime_observation)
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
            profile="sequential",
            construction_pair_custody=construction_pair_custody,
        )
        construction_pair_custody._register_caller_evidence(
            evidence, runtime_observation=runtime_observation
        )
        _revalidate_stored_caller_evidence(evidence, runtime_observation=runtime_observation)
        return evidence
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_caller_evidence(
    *,
    evidence: _ProfileScopedCallerEvidence,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
    | _AgentRunSequentialMemoryOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    runtime_observation=None,
) -> None:
    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or outer_prebinding is not evidence.outer_prebinding
            or selections is not evidence.selections
            or not _outer_type_matches_profile(evidence)
        ):
            raise ValueError
        _revalidate_stored_caller_evidence(evidence, runtime_observation=runtime_observation)
        if (
            _require_evidence_outer(evidence) is not outer_prebinding
            or evidence.selections is not selections
        ):
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_stored_caller_evidence(
    evidence: _ProfileScopedCallerEvidence, *, runtime_observation=None
) -> None:
    try:
        outer = _require_evidence_outer(evidence)
        publications = outer._runtime_publications() if evidence.profile == "sequential" else ()
        # Reuse is explicit and limited to host preparation. Boundary callers
        # hand nothing and acquire a new observation here.
        with (
            observe_runtime_publications(publications)
            if runtime_observation is None
            else nullcontext(runtime_observation)
        ) as observed:
            if evidence.profile == "memory_aware":
                _revalidate_evidence_outer(evidence)
            # The sequential pair checks its exact outer and generation fence
            # as part of proving this lane still belongs to it.
            _revalidate_construction_pair_for_evidence(evidence, runtime_observation=observed)
            current_snapshots = _selection_snapshots(
                selections=evidence.selections,
                capability_name=evidence.capability_name,
            )
            if (
                current_snapshots != evidence.selection_snapshots
                or _require_evidence_outer(evidence) is not outer
            ):
                raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_stored_caller_evidence_and_plan_structure(
    evidence: _ProfileScopedCallerEvidence,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> None:
    """Recheck the complete sequential evidence/plan join without refreshing outer roles."""

    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or evidence.profile != "sequential"
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
        ):
            raise ValueError
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _AgentRunSequentialMemoryOuterPrebinding,
            _SequentialMemoryProfileCallerConstructionPairCustody,
        )

        if (
            type(evidence.outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding
            or type(evidence.construction_pair_custody)
            is not _SequentialMemoryProfileCallerConstructionPairCustody
        ):
            raise ValueError
        execution_identity._revalidate_caller_evidence_and_plan_structure(
            outer_prebinding=evidence.outer_prebinding,
            profile=evidence.profile,
            plan=plan,
        )
        if (
            _selection_snapshots(
                selections=evidence.selections,
                capability_name=evidence.capability_name,
            )
            != evidence.selection_snapshots
        ):
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _require_evidence_outer(
    evidence: _ProfileScopedCallerEvidence,
) -> _AgentRunMemoryAwareOuterPrebinding | _AgentRunSequentialMemoryOuterPrebinding:
    """Authenticate the closed owner branch without performing its currentness read."""
    if type(evidence) is not _ProfileScopedCallerEvidence:
        raise _unavailable()
    try:
        if evidence.profile == "memory_aware":
            from branespace.app.services.agents.runs.memory_aware.bindings import (
                _AgentRunMemoryAwareOuterPrebinding,
            )

            if type(evidence.outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding:
                raise ValueError
        elif evidence.profile == "sequential":
            from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
                _AgentRunSequentialMemoryOuterPrebinding,
            )

            if type(evidence.outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding:
                raise ValueError
        else:
            raise ValueError
        return evidence.outer_prebinding
    except Exception:
        raise _unavailable() from None


def _revalidate_evidence_outer(evidence: _ProfileScopedCallerEvidence) -> None:
    try:
        _require_evidence_outer(evidence)._revalidate_currentness()
    except Exception:
        raise _unavailable() from None


def _outer_type_matches_profile(evidence: _ProfileScopedCallerEvidence) -> bool:
    try:
        _require_evidence_outer(evidence)
    except Exception:
        return False
    return True


def _revalidate_construction_pair_for_evidence(
    evidence: _ProfileScopedCallerEvidence,
    *,
    runtime_observation=None,
) -> None:
    if evidence.profile == "memory_aware":
        if evidence.construction_pair_custody is not None:
            raise _unavailable()
        return
    if evidence.profile != "sequential":
        raise _unavailable()
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _SequentialMemoryProfileCallerConstructionPairCustody,
    )

    custody = evidence.construction_pair_custody
    if type(custody) is not _SequentialMemoryProfileCallerConstructionPairCustody:
        raise _unavailable()
    custody._revalidate_caller_evidence(evidence, runtime_observation=runtime_observation)


def _revoke_construction_pair_for_evidence(evidence: _ProfileScopedCallerEvidence) -> None:
    if type(evidence) is not _ProfileScopedCallerEvidence:
        return
    if evidence.profile != "sequential":
        return
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _SequentialMemoryProfileCallerConstructionPairCustody,
    )

    custody = evidence.construction_pair_custody
    if type(custody) is _SequentialMemoryProfileCallerConstructionPairCustody:
        custody._revoke_before_transfer()


def _transfer_construction_pair_for_finalization(
    *,
    recall_evidence: _ProfileScopedCallerEvidence,
    observe_evidence: _ProfileScopedCallerEvidence,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    runtime_observation=None,
) -> None:
    if (
        type(recall_evidence) is not _ProfileScopedCallerEvidence
        or type(observe_evidence) is not _ProfileScopedCallerEvidence
    ):
        raise _unavailable()
    if recall_evidence.profile == observe_evidence.profile == "memory_aware":
        if (
            recall_evidence.construction_pair_custody is not None
            or observe_evidence.construction_pair_custody is not None
        ):
            raise _unavailable()
        return
    if recall_evidence.profile != "sequential" or observe_evidence.profile != "sequential":
        raise _unavailable()
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _SequentialMemoryProfileCallerConstructionPairCustody,
    )

    custody = recall_evidence.construction_pair_custody
    if (
        type(custody) is not _SequentialMemoryProfileCallerConstructionPairCustody
        or observe_evidence.construction_pair_custody is not custody
    ):
        raise _unavailable()
    custody._transfer_to_execution_identity(
        recall_evidence=recall_evidence,
        observe_evidence=observe_evidence,
        execution_identity=execution_identity,
        runtime_observation=runtime_observation,
    )


def _revalidate_plan_caller_activation(
    *,
    evidence: _ProfileScopedCallerEvidence,
    caller_activation: object,
    runtime_observation=None,
) -> None:
    # Both admitted owner implementations refresh their own source/runtime
    # evidence before checking the exact retained activation object.
    outer = _require_evidence_outer(evidence)
    if runtime_observation is None:
        outer._revalidate_memory_plan_caller_activation(caller_activation)
    else:
        outer._revalidate_memory_plan_caller_activation(
            caller_activation, runtime_observation=runtime_observation
        )
    if _require_evidence_outer(evidence) is not outer:
        raise _unavailable()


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
    runtime_observation=None,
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
        _revalidate_plan_caller_activation(
            evidence=evidence,
            caller_activation=caller_activation,
            runtime_observation=runtime_observation,
        )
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


def _validate_execution_identity_final_plan(
    *,
    evidence: _ProfileScopedCallerEvidence,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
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
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
        ):
            raise ValueError
        sequential = evidence.profile == "sequential"
        if sequential:
            retained_evidence = (
                evidence.outer_prebinding,
                evidence.profile,
                evidence.role,
                evidence.capability_name,
                evidence.selections,
                evidence.selection_snapshots,
                evidence.construction_pair_custody,
            )
        else:
            _revalidate_evidence_outer(evidence)
            execution_identity._revalidate_caller_evidence(
                outer_prebinding=evidence.outer_prebinding,
                profile=evidence.profile,
            )
        if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME:
            plan_type = PreparedMemoryRecallPlan
            participant_type = PreparedMemoryRecallParticipant
        elif evidence.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
            plan_type = PreparedMemoryObservePlan
            participant_type = PreparedMemoryObserveParticipant
        else:
            raise ValueError
        if type(plan) is not plan_type:
            raise ValueError
        metadata_plan = (
            execution_identity._snapshot_for_plan(plan)._materialize() if sequential else plan
        )
        metadata_plan.__post_init__()
        if sequential:
            _revalidate_stored_caller_evidence_and_plan_structure(
                evidence, execution_identity, plan
            )
        else:
            _revalidate_plan_caller_activation(
                evidence=evidence,
                caller_activation=plan.caller_activation,
            )
            execution_identity._revalidate_plan(plan)
        if len(metadata_plan.participants) != len(evidence.selection_snapshots):
            raise ValueError
        for participant, snapshot in zip(
            metadata_plan.participants,
            evidence.selection_snapshots,
            strict=True,
        ):
            if type(participant) is not participant_type:
                raise ValueError
            participant.__post_init__()
            if (
                participant.caller_activation is not metadata_plan.caller_activation
                or not _prepared_selection_matches_prebinding(
                    participant=participant,
                    snapshot=snapshot,
                    capability_name=evidence.capability_name,
                )
            ):
                raise ValueError
        if sequential and (
            evidence.outer_prebinding is not retained_evidence[0]
            or evidence.profile != retained_evidence[1]
            or evidence.role != retained_evidence[2]
            or evidence.capability_name != retained_evidence[3]
            or evidence.selections is not retained_evidence[4]
            or evidence.selection_snapshots is not retained_evidence[5]
            or evidence.construction_pair_custody is not retained_evidence[6]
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
    """Preserve the exact standalone ADR-121 lane-finalization contract."""

    try:
        from branespace.app.services.agents.runs.memory_aware.bindings import (
            _AgentRunMemoryAwareOuterPrebinding,
        )

        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or evidence.profile != "memory_aware"
            or type(evidence.outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        ):
            raise ValueError
        _revalidate_evidence_outer(evidence)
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
        _revalidate_plan_caller_activation(
            evidence=evidence,
            caller_activation=plan.caller_activation,
        )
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


def _published_caller_evidence_coordinates(evidence):
    if type(evidence) is not _ProfileScopedCallerEvidence:
        raise _unavailable()
    if any(
        type(value) is not str
        for value in (evidence.profile, evidence.role, evidence.capability_name)
    ):
        raise _unavailable()
    return (
        evidence.outer_prebinding,
        evidence.profile,
        evidence.role,
        evidence.capability_name,
        evidence.selections,
        evidence.selection_snapshots,
        evidence.construction_pair_custody,
    )


def _revalidate_published_caller_evidence(
    *, evidence, execution_identity, plan, snapshot, coordinates
):
    """Check live ownership around immutable facts already joined at seal mint."""
    current = _published_caller_evidence_coordinates(evidence)
    if (
        any(current[i] is not coordinates[i] for i in (0, 4, 5, 6))
        or any(current[i] != coordinates[i] for i in (1, 2, 3))
        or current[1] != "sequential"
        or execution_identity._snapshot_for_plan(plan) is not snapshot
    ):
        raise _unavailable()
    outer = _require_evidence_outer(evidence)
    execution_identity._revalidate_caller_evidence_and_plan_structure(
        outer_prebinding=outer,
        profile="sequential",
        plan=plan,
    )
    final = _published_caller_evidence_coordinates(evidence)
    if any(final[i] is not current[i] for i in (0, 4, 5, 6)) or any(
        final[i] != current[i] for i in (1, 2, 3)
    ):
        raise _unavailable()
