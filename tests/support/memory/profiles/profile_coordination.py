from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _prepare_memory_profile_plan_coordinations,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from tests.support.extensions.runtime_loading import mount_handoff, mounted_fixture
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import _profile_recall_selections

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


@dataclass(frozen=True, slots=True)
class _JoinFixture:
    fixture: profile_fixtures._Fixture
    recall_admitted: _AdmittedMemoryRecallProfilePlan
    observe_admitted: _AdmittedMemoryObserveProfilePlan
    binding: AgentRunMemoryAwareBinding
    authority_scope: AgentRunMemoryAwareAuthorityScope
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal

    @property
    def mounted_runtime(self):
        return self.fixture.mounted_runtime


def _build_join_fixture(
    root: Path,
    *,
    recall_count: int,
    observe_count: int,
    no_persistence_observe: bool = False,
    with_memory_provider_databases: bool = False,
    sequential_contract: bool = False,
) -> _JoinFixture:
    fixture = profile_fixtures._build_fixture(
        root,
        with_memory_provider_databases=with_memory_provider_databases,
    )
    with mount_handoff(fixture.mounted_runtime):
        return _join_profile(
            fixture, recall_count, observe_count, no_persistence_observe, sequential_contract
        )


def _join_profile(
    fixture, recall_count, observe_count, no_persistence_observe, sequential_contract
) -> _JoinFixture:
    if sequential_contract and (recall_count != 1 or observe_count != 1):
        raise ValueError("the sequential Memory fixture requires one Recall and one Observe.")
    recall_selections = _profile_recall_selections(fixture, count=recall_count)
    observe_policy_id = (
        _NO_PERSISTENCE_POLICY_ID if no_persistence_observe else _PERSISTENCE_ADMITTED_POLICY_ID
    )
    observe_source = (
        (replace(fixture.observe_prebinding[1], participant_ordinal=0),)
        if sequential_contract
        else fixture.observe_prebinding[:observe_count]
    )
    observe_selections = tuple(
        replace(
            selection,
            policy=MemoryPolicyProfile(observe_policy_id),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        )
        for selection in observe_source
    )
    if sequential_contract:
        fixed_profiles = {
            "recipient": MemoryRecipientProfile("agent.memory_recipient.sequential_agent.v1"),
            "downstream_flow": MemoryDownstreamFlowProfile(
                "agent.memory_downstream_flow.sequential_bound_model.v1"
            ),
            "policy": MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            "limits": MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        }
        recall_selections = (
            replace(
                recall_selections[0],
                dependency_id="agent.memory_dependency.recall.v1",
                **fixed_profiles,
            ),
        )
        observe_selections = (
            replace(
                observe_selections[0],
                dependency_id="agent.memory_dependency.observe.v1",
                **fixed_profiles,
            ),
        )
    recall_claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=recall_selections,
    )
    observe_claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=observe_selections,
    )
    recall_admitted = _admit_memory_recall_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=recall_selections,
        ),
        admission_lease=recall_claim._begin_plan_admission(selections=recall_selections),
    )
    observe_admitted = _admit_memory_observe_profile_plan(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=observe_selections,
        ),
        admission_lease=observe_claim._begin_plan_admission(selections=observe_selections),
    )
    binding, authority_scope = profile_fixtures._outer_binding(
        fixture,
        recall_plan=recall_admitted.plan,
        observe_plan=observe_admitted.plan,
    )
    recall_caller_seal, observe_caller_seal = _finalize_memory_profile_scoped_callers(
        recall_claim=recall_claim,
        observe_claim=observe_claim,
        binding=binding,
        authority_scope=authority_scope,
        recall_plan=recall_admitted.plan,
        observe_plan=observe_admitted.plan,
    )
    return _JoinFixture(
        fixture=fixture,
        recall_admitted=recall_admitted,
        observe_admitted=observe_admitted,
        binding=binding,
        authority_scope=authority_scope,
        recall_caller_seal=recall_caller_seal,
        observe_caller_seal=observe_caller_seal,
    )


_joined_fixture = partial(mounted_fixture, _build_join_fixture)


def _prepare_joined(
    joined: _JoinFixture,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    return _prepare_memory_profile_plan_coordinations(**_prepare_arguments(joined))


def _prepare_arguments(joined: _JoinFixture) -> dict[str, Any]:
    return {
        "home": joined.fixture.memory.app_home,
        "plugin_source_roots": (joined.fixture.memory.source_root,),
        "mounted_runtime": joined.fixture.mounted_runtime,
        "binding": joined.binding,
        "authority_scope": joined.authority_scope,
        "recall_admitted": joined.recall_admitted,
        "observe_admitted": joined.observe_admitted,
        "recall_caller_seal": joined.recall_caller_seal,
        "observe_caller_seal": joined.observe_caller_seal,
    }
