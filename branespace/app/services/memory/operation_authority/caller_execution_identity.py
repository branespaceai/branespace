"""Closed caller-execution identity shared by exact Memory profile lanes.

ADR-121's ordinary Memory-aware agent profile and ADR-123's sequential agent
profile have different outer bindings.  This module is the only place where
those identities form a closed union.  Downstream Memory coordination retains
this nominal wrapper and never guesses an execution profile from attributes.
"""

from __future__ import annotations

from threading import RLock
from typing import TYPE_CHECKING, NoReturn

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
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from .prepared_pair_snapshot import (
    _capture_payload_witness,
    _PreparedMemoryPairSnapshot,
    _PreparedMemoryPlanSnapshot,
    _require_payload_witness,
)

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
    )

__all__: tuple[str, ...] = ()

_LEGACY_MINT_GUARD = object()
_SEQUENTIAL_MINT_GUARD = object()
_EXECUTION_IDENTITY_UNAVAILABLE = "Memory profile caller execution identity unavailable."


class _MemoryProfileCallerExecutionIdentityUnavailable(RuntimeError):
    """Raised when a closed caller-execution identity cannot be proven."""


class _MemoryProfileCallerExecutionIdentity:
    """Opaque exact identity for one admitted Recall/Observe plan pair."""

    __slots__ = (
        "__agent_role_view",
        "__authority_scope",
        "__binding",
        "__branch",
        "__lock",
        "__model_role_view",
        "__observe_lane_views",
        "__observe_plan",
        "__outer_prebinding",
        "__recall_lane_views",
        "__recall_plan",
        "__retired_observe",
        "__retired_recall",
        "__snapshot",
        "__plan_snapshots",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        branch: str,
        outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
        | _AgentRunSequentialMemoryOuterPrebinding,
        binding: AgentRunMemoryAwareBinding | SequentialAgentRunBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope | SequentialAgentRunAuthorityScope,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> None:
        if (_guard is _LEGACY_MINT_GUARD and branch == "memory_aware") or (
            _guard is _SEQUENTIAL_MINT_GUARD and branch == "sequential"
        ):
            pass
        else:
            raise _unavailable()
        self.__branch = branch
        self.__outer_prebinding = outer_prebinding
        self.__binding = binding
        self.__authority_scope = authority_scope
        self.__recall_plan = recall_plan
        self.__observe_plan = observe_plan
        self.__snapshot = None
        self.__plan_snapshots = None
        original_bytes = (
            (canonical_json_bytes(binding.payload), canonical_json_bytes(authority_scope.payload))
            if branch == "sequential"
            else None
        )
        self.__agent_role_view = _normalized_agent_role_view(branch, binding)
        self.__model_role_view = _normalized_model_role_view(branch, binding)
        self.__recall_lane_views = _normalized_lane_views(recall_plan)
        self.__observe_lane_views = _normalized_lane_views(observe_plan)
        self.__retired_recall = False
        self.__retired_observe = False
        self.__state = "live"
        self.__lock = RLock()
        self._revalidate_currentness(runtime_observation=runtime_observation)
        if branch == "sequential":
            witness = _validate_sequential_identity_structure(
                outer_prebinding=outer_prebinding,
                binding=binding,
                authority_scope=authority_scope,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
            )
            if (witness[0][1], witness[1][1]) != original_bytes:
                raise _unavailable()
            from .prepared_pair_snapshot import _capture_prepared_memory_pair

            snapshot = _capture_prepared_memory_pair(
                outer=outer_prebinding,
                binding=binding,
                authority_scope=authority_scope,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
            )
            # Prove the detached facts themselves before publishing them. The
            # custody tokens remain the original objects; only values are copied.
            copied_binding, copied_scope, copied_recall, copied_observe = snapshot._materialize()
            copied_binding.__post_init__()
            copied_scope.__post_init__()
            _validate_sequential_plan_join(copied_binding.payload, copied_recall, copied_observe)
            if (
                canonical_json_bytes(copied_binding.payload) != witness[0][1]
                or canonical_json_bytes(copied_scope.payload) != witness[1][1]
            ):
                raise _unavailable()
            self.__snapshot = snapshot
            self.__plan_snapshots = (snapshot._plan(recall_plan), snapshot._plan(observe_plan))
            self._require_sequential_payloads(
                outer_prebinding=outer_prebinding,
                binding=binding,
                authority_scope=authority_scope,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
            )

    def _runtime_publications(self):
        self._revalidate_structure()
        with self.__lock:
            return (
                self.__outer_prebinding._runtime_publications()
                if self.__branch == "sequential"
                else ()
            )

    def _revalidate_currentness(self, *, runtime_observation=None) -> None:
        self._revalidate_structure()
        with self.__lock:
            branch = self.__branch
            outer = self.__outer_prebinding
        if branch == "sequential":
            from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
                _AgentRunSequentialMemoryOuterPrebinding,
            )

            if type(outer) is not _AgentRunSequentialMemoryOuterPrebinding:
                raise _unavailable()
            outer._revalidate_currentness(runtime_observation=runtime_observation)
            self._revalidate_structure()

    def _revalidate_structure(self) -> None:
        """Recheck retained exact objects without refreshing sequential outer evidence."""

        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            branch = self.__branch
            outer = self.__outer_prebinding
            binding = self.__binding
            authority = self.__authority_scope
            recall_plan = self.__recall_plan
            observe_plan = self.__observe_plan
            agent_role_view = self.__agent_role_view
            model_role_view = self.__model_role_view
            recall_lane_views = self.__recall_lane_views
            observe_lane_views = self.__observe_lane_views
            witness = self.__snapshot
        if branch == "memory_aware":
            _validate_legacy_identity(
                outer_prebinding=outer,
                binding=binding,
                authority_scope=authority,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
            )
        elif branch == "sequential":
            if witness is None:
                _validate_sequential_identity_structure(
                    outer_prebinding=outer,
                    binding=binding,
                    authority_scope=authority,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
            else:
                from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
                    _AgentRunSequentialMemoryOuterPrebinding,
                )

                if type(outer) is not _AgentRunSequentialMemoryOuterPrebinding:
                    raise _unavailable()
                # The outer join already proves these exact retained records
                # around the plan and role comparisons. Consume its fresh exit
                # snapshot, then keep our own final proof around role views.
                payload = outer._revalidate_retained_execution_join_structure(
                    execution_identity=self,
                    binding=binding,
                    authority_scope=authority,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
        else:
            raise _unavailable()
        with self.__lock:
            if (
                self.__branch != branch
                or self.__outer_prebinding is not outer
                or self.__binding is not binding
                or self.__authority_scope is not authority
                or self.__snapshot is not witness
                or self.__recall_plan is not recall_plan
                or self.__observe_plan is not observe_plan
                or self.__agent_role_view != agent_role_view
                or self.__model_role_view != model_role_view
                or self.__recall_lane_views != recall_lane_views
                or self.__observe_lane_views != observe_lane_views
                or self.__state != "live"
                or (
                    _normalized_sequential_agent_role_view(payload)
                    if witness is not None
                    else _normalized_agent_role_view(branch, binding)
                )
                != agent_role_view
                or (
                    _normalized_sequential_model_role_view(payload)
                    if witness is not None
                    else _normalized_model_role_view(branch, binding)
                )
                != model_role_view
                or (witness is None and _normalized_lane_views(recall_plan) != recall_lane_views)
                or (witness is None and _normalized_lane_views(observe_plan) != observe_lane_views)
            ):
                raise _unavailable()
            if witness is not None:
                self._require_sequential_payloads(
                    outer_prebinding=outer,
                    binding=binding,
                    authority_scope=authority,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )

    def _require_sequential_payloads(
        self, *, outer_prebinding, binding, authority_scope, recall_plan, observe_plan
    ):
        """Read immutable published facts after checking exact live custody."""
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
            _AgentRunSequentialMemoryOuterPrebinding,
        )

        from .prepared_pair_snapshot import _PreparedMemoryPairSnapshot

        if (
            type(self) is not _MemoryProfileCallerExecutionIdentity
            or type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(recall_plan) is not PreparedMemoryRecallPlan
            or type(observe_plan) is not PreparedMemoryObservePlan
        ):
            raise _unavailable()
        with self.__lock:
            snapshot = self.__snapshot
            if (
                self.__state != "live"
                or self.__branch != "sequential"
                or type(snapshot) is not _PreparedMemoryPairSnapshot
                or self.__outer_prebinding is not outer_prebinding
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__recall_plan is not recall_plan
                or self.__observe_plan is not observe_plan
            ):
                raise _unavailable()
            snapshot._require_tokens(
                outer=outer_prebinding,
                binding=binding,
                authority_scope=authority_scope,
                recall_plan=recall_plan,
                observe_plan=observe_plan,
            )
            return snapshot.payloads

    def _snapshot_for_plan(self, plan):
        """Return this exact live pair's immutable facts; legacy stays explicit."""
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            if plan is not self.__recall_plan and plan is not self.__observe_plan:
                raise _unavailable()
            if self.__branch == "memory_aware":
                return None
            if (
                self.__branch != "sequential"
                or type(self.__plan_snapshots) is not tuple
                or len(self.__plan_snapshots) != 2
                or type(self.__snapshot) is not _PreparedMemoryPairSnapshot
            ):
                raise _unavailable()
            ordinal = 0 if plan is self.__recall_plan else 1
            snapshot = self.__plan_snapshots[ordinal]
            if (
                type(snapshot) is not _PreparedMemoryPlanSnapshot
                or snapshot[0] is not self.__snapshot
                or type(snapshot[1]) is not int
                or snapshot[1] != ordinal
            ):
                raise _unavailable()
            snapshot._require_tokens()
            return snapshot

    def _retire_plan_from_coordination(
        self,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Retire one sequential lane; revoke its shared outer only after both."""

        with self.__lock:
            if self.__branch != "sequential":
                return
            if self.__state == "revoked":
                return
            if self.__state != "live":
                raise _unavailable()
            if plan is self.__recall_plan:
                if self.__retired_recall:
                    return
            elif plan is self.__observe_plan:
                if self.__retired_observe:
                    return
            else:
                raise _unavailable()
        self._revalidate_structure()
        outer_to_revoke: object | None = None
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            if plan is self.__recall_plan:
                self.__retired_recall = True
            elif plan is self.__observe_plan:
                self.__retired_observe = True
            else:
                raise _unavailable()
            if self.__retired_recall and self.__retired_observe:
                self.__state = "revoked"
                outer_to_revoke = self.__outer_prebinding
        if outer_to_revoke is not None:
            _revoke_sequential_outer(outer_to_revoke)

    def _retire_plan_from_response_construction_cleanup(
        self,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Retire one selected-v2 lane; its retained root cleans the outer last."""

        with self.__lock:
            if self.__branch != "sequential":
                raise _unavailable()
            if plan is self.__recall_plan:
                if self.__retired_recall:
                    return
                self.__retired_recall = True
            elif plan is self.__observe_plan:
                if self.__retired_observe:
                    return
                self.__retired_observe = True
            else:
                raise _unavailable()
            if self.__retired_recall and self.__retired_observe:
                self.__state = "revoked"

    def _revoke(self) -> None:
        """Abandon the whole transferred pair and its sequential outer."""

        outer_to_revoke: object | None = None
        with self.__lock:
            if self.__state == "revoked":
                return
            self.__state = "revoked"
            if self.__branch == "sequential":
                outer_to_revoke = self.__outer_prebinding
        if outer_to_revoke is not None:
            _revoke_sequential_outer(outer_to_revoke)

    def _revalidate_caller_evidence(
        self,
        *,
        outer_prebinding: object,
        profile: str,
        runtime_observation=None,
    ) -> None:
        with self.__lock:
            if profile != self.__branch or outer_prebinding is not self.__outer_prebinding:
                raise _unavailable()
        self._revalidate_currentness(runtime_observation=runtime_observation)

    def _revalidate_caller_evidence_and_plan_structure(
        self,
        *,
        outer_prebinding: object,
        profile: str,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Validate one exact evidence/plan join without repeating its identity walk."""
        with self.__lock:
            if (
                self.__state != "live"
                or profile != self.__branch
                or outer_prebinding is not self.__outer_prebinding
                or (plan is not self.__recall_plan and plan is not self.__observe_plan)
            ):
                raise _unavailable()
        self._revalidate_structure()
        with self.__lock:
            if (
                self.__state != "live"
                or profile != self.__branch
                or outer_prebinding is not self.__outer_prebinding
                or (plan is not self.__recall_plan and plan is not self.__observe_plan)
            ):
                raise _unavailable()

    def _revalidate_plan(
        self,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            if plan is not self.__recall_plan and plan is not self.__observe_plan:
                raise _unavailable()
        self._revalidate_currentness()

    def _revalidate_plan_structure(
        self,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            if plan is not self.__recall_plan and plan is not self.__observe_plan:
                raise _unavailable()
        self._revalidate_structure()

    def _revalidate_pair(
        self,
        *,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> None:
        with self.__lock:
            if recall_plan is not self.__recall_plan or observe_plan is not self.__observe_plan:
                raise _unavailable()
        self._revalidate_currentness(runtime_observation=runtime_observation)
        with self.__lock:
            if (
                self.__state != "live"
                or recall_plan is not self.__recall_plan
                or observe_plan is not self.__observe_plan
            ):
                raise _unavailable()

    def _revalidate_pair_structure(
        self,
        *,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            if recall_plan is not self.__recall_plan or observe_plan is not self.__observe_plan:
                raise _unavailable()
        self._revalidate_structure()

    def _require_exact_legacy(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
    ) -> None:
        with self.__lock:
            if (
                self.__branch != "memory_aware"
                or binding is not self.__binding
                or authority_scope is not self.__authority_scope
            ):
                raise _unavailable()
        self._revalidate_currentness()

    def _require_exact_sequential(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        with self.__lock:
            if (
                self.__branch != "sequential"
                or binding is not self.__binding
                or authority_scope is not self.__authority_scope
            ):
                raise _unavailable()
        self._revalidate_currentness()

    def _require_exact_sequential_structure(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        with self.__lock:
            if (
                self.__branch != "sequential"
                or binding is not self.__binding
                or authority_scope is not self.__authority_scope
            ):
                raise _unavailable()
        self._revalidate_structure()

    def _sequential_evidence(
        self,
    ) -> tuple[
        SequentialAgentRunBinding,
        SequentialAgentRunAuthorityScope,
        PreparedMemoryRecallPlan,
        PreparedMemoryObservePlan,
    ]:
        with self.__lock:
            if (
                self.__branch != "sequential"
                or type(self.__binding) is not SequentialAgentRunBinding
                or type(self.__authority_scope) is not SequentialAgentRunAuthorityScope
            ):
                raise _unavailable()
            result = (
                self.__binding,
                self.__authority_scope,
                self.__recall_plan,
                self.__observe_plan,
            )
        self._revalidate_currentness()
        return result

    def _sequential_evidence_structure(
        self,
    ) -> tuple[
        SequentialAgentRunBinding,
        SequentialAgentRunAuthorityScope,
        PreparedMemoryRecallPlan,
        PreparedMemoryObservePlan,
    ]:
        with self.__lock:
            if (
                self.__branch != "sequential"
                or type(self.__binding) is not SequentialAgentRunBinding
                or type(self.__authority_scope) is not SequentialAgentRunAuthorityScope
            ):
                raise _unavailable()
            result = (
                self.__binding,
                self.__authority_scope,
                self.__recall_plan,
                self.__observe_plan,
            )
        self._revalidate_structure()
        return result

    def _legacy_evidence(
        self,
    ) -> tuple[
        AgentRunMemoryAwareBinding,
        AgentRunMemoryAwareAuthorityScope,
        PreparedMemoryRecallPlan,
        PreparedMemoryObservePlan,
    ]:
        with self.__lock:
            if (
                self.__branch != "memory_aware"
                or type(self.__binding) is not AgentRunMemoryAwareBinding
                or type(self.__authority_scope) is not AgentRunMemoryAwareAuthorityScope
            ):
                raise _unavailable()
            result = (
                self.__binding,
                self.__authority_scope,
                self.__recall_plan,
                self.__observe_plan,
            )
        self._revalidate_currentness()
        return result

    def __copy__(self) -> NoReturn:
        raise TypeError(_EXECUTION_IDENTITY_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_EXECUTION_IDENTITY_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_EXECUTION_IDENTITY_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_EXECUTION_IDENTITY_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<Memory profile caller execution identity>"


def _mint_legacy_memory_profile_caller_execution_identity(
    *,
    outer_prebinding: object,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
) -> _MemoryProfileCallerExecutionIdentity:
    try:
        _validate_legacy_identity(
            outer_prebinding=outer_prebinding,
            binding=binding,
            authority_scope=authority_scope,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
        return _MemoryProfileCallerExecutionIdentity(
            _guard=_LEGACY_MINT_GUARD,
            branch="memory_aware",
            outer_prebinding=outer_prebinding,
            binding=binding,
            authority_scope=authority_scope,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
    except _MemoryProfileCallerExecutionIdentityUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _mint_sequential_memory_profile_caller_execution_identity(
    *,
    outer_prebinding: object,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    runtime_observation=None,
) -> _MemoryProfileCallerExecutionIdentity:
    try:
        return _MemoryProfileCallerExecutionIdentity(
            _guard=_SEQUENTIAL_MINT_GUARD,
            branch="sequential",
            outer_prebinding=outer_prebinding,
            binding=binding,
            authority_scope=authority_scope,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
            runtime_observation=runtime_observation,
        )
    except _MemoryProfileCallerExecutionIdentityUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _validate_legacy_identity(
    *,
    outer_prebinding: object,
    binding: object,
    authority_scope: object,
    recall_plan: object,
    observe_plan: object,
) -> None:
    from branespace.app.services.agents.runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )

    if (
        type(outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding
        or type(binding) is not AgentRunMemoryAwareBinding
        or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        or type(recall_plan) is not PreparedMemoryRecallPlan
        or type(observe_plan) is not PreparedMemoryObservePlan
    ):
        raise _unavailable()
    binding.__post_init__()
    authority_scope.__post_init__()
    validate_agent_run_memory_aware_authority_scope_matches_binding(
        authority_scope,
        binding,
    )
    outer_prebinding._revalidate_currentness()
    outer_prebinding._revalidate_memory_plan_caller_activation(recall_plan.caller_activation)
    outer_prebinding._revalidate_memory_plan_caller_activation(observe_plan.caller_activation)
    outer_prebinding._revalidate_outer_binding_roles(binding)
    _validate_legacy_lane(
        plan=recall_plan,
        binding_entries=binding.payload["memory_recall_providers"],
        authority_entries=authority_scope.payload["memory_recall_authority_scopes"],
        role="agent.run.memory_recall_provider",
        participant_type=PreparedMemoryRecallParticipant,
    )
    _validate_legacy_lane(
        plan=observe_plan,
        binding_entries=binding.payload["memory_observe_providers"],
        authority_entries=authority_scope.payload["memory_observe_authority_scopes"],
        role="agent.run.memory_observe_provider",
        participant_type=PreparedMemoryObserveParticipant,
    )


def _validate_legacy_lane(
    *,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    binding_entries: object,
    authority_entries: object,
    role: str,
    participant_type: type[PreparedMemoryRecallParticipant]
    | type[PreparedMemoryObserveParticipant],
) -> None:
    plan.__post_init__()
    if any(type(participant) is not participant_type for participant in plan.participants):
        raise _unavailable()
    expected_bindings = tuple(
        {
            "role": role,
            "binding": participant.binding.payload,
            "binding_digest": participant.binding.digest,
            "authority_scope_schema_id": participant.authority_scope.schema_id,
            "authority_scope_digest": participant.authority_scope.digest,
        }
        for participant in plan.participants
    )
    expected_authorities = tuple(
        {
            "role": role,
            "participant_ordinal": participant.selection.participant_ordinal,
            "participant_required": participant.selection.participant_required,
            "authority_scope_schema_id": participant.authority_scope.schema_id,
            "authority_scope": participant.authority_scope.payload,
        }
        for participant in plan.participants
    )
    if tuple(binding_entries) != expected_bindings or tuple(authority_entries) != (
        expected_authorities
    ):
        raise _unavailable()


def _validate_sequential_identity_structure(
    *,
    outer_prebinding: object,
    binding: object,
    authority_scope: object,
    recall_plan: object,
    observe_plan: object,
):
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
    )

    if (
        type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding
        or type(binding) is not SequentialAgentRunBinding
        or type(authority_scope) is not SequentialAgentRunAuthorityScope
        or type(recall_plan) is not PreparedMemoryRecallPlan
        or type(observe_plan) is not PreparedMemoryObservePlan
        or len(recall_plan.participants) != 1
        or len(observe_plan.participants) != 1
    ):
        raise _unavailable()
    binding.__post_init__()
    binding_witness = _capture_payload_witness(binding)
    authority_scope.__post_init__()
    authority_witness = _capture_payload_witness(authority_scope)
    if authority_scope.payload["binding_digest"] != binding.digest:
        raise _unavailable()
    _validate_sequential_plan_join(binding.payload, recall_plan, observe_plan)
    outer_prebinding._revalidate_execution_join_structure(
        binding=binding,
        authority_scope=authority_scope,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
    )

    _require_payload_witness(binding, binding_witness)
    _require_payload_witness(authority_scope, authority_witness)
    return binding_witness, authority_witness


def _validate_sequential_plan_join(payload, recall_plan, observe_plan) -> None:
    if (
        type(recall_plan) is not PreparedMemoryRecallPlan
        or type(observe_plan) is not PreparedMemoryObservePlan
        or len(recall_plan.participants) != 1
        or len(observe_plan.participants) != 1
    ):
        raise _unavailable()
    recall_plan.__post_init__()
    observe_plan.__post_init__()
    recall = recall_plan.participants[0]
    observe = observe_plan.participants[0]
    if (
        type(recall) is not PreparedMemoryRecallParticipant
        or type(observe) is not PreparedMemoryObserveParticipant
    ):
        raise _unavailable()
    recall.__post_init__()
    observe.__post_init__()
    if (
        payload["memory_mode"] != "bound"
        or recall_plan.caller_activation is not observe_plan.caller_activation
        or recall.caller_activation is not recall_plan.caller_activation
        or observe.caller_activation is not observe_plan.caller_activation
        or recall.provider_activation != observe.provider_activation
        or recall.selection.participant_ordinal != 0
        or recall.selection.participant_required is not True
        or observe.selection.participant_ordinal != 0
        or observe.selection.participant_required is not True
        or recall.binding.caller_plugin_id != payload["agent_provider_plugin_id"]
        or observe.binding.caller_plugin_id != payload["agent_provider_plugin_id"]
        or recall.provider.provider_plugin_id != observe.provider.provider_plugin_id
        or recall.provider.provider_plugin_id != payload["memory_plugin_id"]
        or recall.provider.provider_id != payload["memory_recall_provider_id"]
        or observe.provider.provider_id != payload["memory_observe_provider_id"]
        or recall.binding.digest != payload["memory_recall_binding_digest"]
        or observe.binding.digest != payload["memory_observe_binding_digest"]
        or recall.authority_scope.digest != payload["memory_recall_authority_scope_digest"]
        or observe.authority_scope.digest != payload["memory_observe_authority_scope_digest"]
        or recall.selection.memory_scope != observe.selection.memory_scope
        or recall.selection.memory_scope.memory_scope_id != payload["memory_scope_id"]
        or recall.binding.payload["memory_scope_digest"] != payload["memory_scope_digest"]
        or observe.binding.payload["memory_scope_digest"] != payload["memory_scope_digest"]
        or recall.selection.recipient != observe.selection.recipient
        or recall.selection.recipient.recipient_id != payload["memory_recipient_id"]
        or recall.selection.downstream_flow != observe.selection.downstream_flow
        or recall.selection.downstream_flow.downstream_flow_id
        != payload["memory_downstream_flow_id"]
        or recall.selection.policy != observe.selection.policy
        or recall.selection.policy.policy_id != payload["memory_policy_id"]
        or recall.selection.limits != observe.selection.limits
        or recall.selection.limits.limits_id != payload["memory_limits_id"]
        or recall.selection.dependency.dependency_id != payload["memory_recall_dependency_id"]
        or observe.selection.dependency.dependency_id != payload["memory_observe_dependency_id"]
        or payload["memory_recall_dependency_id"] != "agent.memory_dependency.recall.v1"
        or payload["memory_observe_dependency_id"] != "agent.memory_dependency.observe.v1"
    ):
        raise _unavailable()


def _normalized_agent_role_view(branch: str, binding: object) -> tuple[object, ...]:
    if branch == "memory_aware" and type(binding) is AgentRunMemoryAwareBinding:
        value = binding.payload["agent_provider"]
        return (
            value["provider_id"],
            value["provider_plugin_id"],
            value["activated_manifest_digest"],
            value["runtime_artifact_revision"],
            binding.payload["runtime_requirement_digest"],
        )
    if branch == "sequential" and type(binding) is SequentialAgentRunBinding:
        return _normalized_sequential_agent_role_view(binding.payload)
    raise _unavailable()


def _normalized_sequential_agent_role_view(value) -> tuple[object, ...]:
    return (
        value["agent_provider_id"],
        value["agent_provider_plugin_id"],
        value["agent_manifest_digest"],
        value["agent_runtime_artifact_revision"],
        value["runtime_requirement_digest"],
        value["agent_contract_steward_plugin_id"],
        value["agent_contract_id"],
        value["agent_contract_digest"],
        value["agent_runtime_sidecar_steward_plugin_id"],
        value["agent_runtime_sidecar_contract_id"],
        value["agent_runtime_sidecar_contract_digest"],
    )


def _revoke_sequential_outer(outer_prebinding: object) -> None:
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
    )

    if type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding:
        raise _unavailable()
    outer_prebinding._revoke()


def _normalized_model_role_view(branch: str, binding: object) -> tuple[object, ...]:
    if branch == "memory_aware" and type(binding) is AgentRunMemoryAwareBinding:
        value = binding.payload["model_provider"]
        return (
            value["provider_id"],
            value["provider_plugin_id"],
            value["activated_manifest_digest"],
            value["runtime_artifact_revision"],
            binding.payload["selected_model_id"],
            binding.payload["model_authority_scope_digest"],
        )
    if branch == "sequential" and type(binding) is SequentialAgentRunBinding:
        return _normalized_sequential_model_role_view(binding.payload)
    raise _unavailable()


def _normalized_sequential_model_role_view(value) -> tuple[object, ...]:
    return (
        value["model_provider_id"],
        value["model_provider_plugin_id"],
        value["model_manifest_digest"],
        value["model_runtime_artifact_revision"],
        value["model_id"],
        value["model_contract_steward_plugin_id"],
        value["model_contract_id"],
        value["model_contract_digest"],
        value["model_runtime_sidecar_steward_plugin_id"],
        value["model_runtime_sidecar_contract_id"],
        value["model_runtime_sidecar_contract_digest"],
        value["model_authority_scope_schema_id"],
        value["model_authority_scope_digest"],
    )


def _normalized_lane_views(
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> tuple[tuple[object, ...], ...]:
    if type(plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan):
        raise _unavailable()
    return tuple(
        (
            participant.provider.provider_id,
            participant.provider.provider_plugin_id,
            participant.provider_activation.manifest_digest,
            participant.provider_activation.runtime_artifact_revision,
            participant.provider_contract.steward_plugin_id,
            participant.provider_contract.contract_id,
            participant.provider_contract.contract_digest,
            participant.binding.digest,
            participant.authority_scope.schema_id,
            participant.authority_scope.digest,
            participant.selection.participant_ordinal,
            participant.selection.participant_required,
            participant.selection.memory_scope.memory_scope_id,
            participant.binding.payload["memory_scope_digest"],
            participant.selection.recipient.recipient_id,
            participant.selection.downstream_flow.downstream_flow_id,
            participant.selection.policy.policy_id,
            participant.selection.limits.limits_id,
            participant.selection.dependency.dependency_id,
            participant.selection.dependency.owner_activation.plugin_id,
            participant.selection.dependency.owner_activation.manifest_digest,
            participant.selection.dependency.owner_activation.runtime_artifact_revision,
        )
        for participant in plan.participants
    )


def _unavailable() -> _MemoryProfileCallerExecutionIdentityUnavailable:
    return _MemoryProfileCallerExecutionIdentityUnavailable(_EXECUTION_IDENTITY_UNAVAILABLE)
