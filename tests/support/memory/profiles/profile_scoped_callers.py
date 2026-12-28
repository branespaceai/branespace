from __future__ import annotations

import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from tests.support.capabilities.admission import activate_capability_fixtures
from tests.support.extensions.runtime_loading import mount_handoff, mounted_fixture
from tests.support.memory.operations.operation_plans import (
    _build_fixture as _build_memory_plan_fixture,
)
from tests.support.memory.operations.operation_plans import (
    _Fixture as _MemoryPlanFixture,
)
from tests.support.memory.operations.operation_plans import (
    _observe_selection,
    _prepare_observe_plan,
    _prepare_recall_plan,
    _recall_selection,
)
from tests.support.plugins.lifecycle import runtime_manifest_data as _base_manifest
from tests.support.plugins.lifecycle import write_fixture_json as _write_json
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

_AGENT_PLUGIN_ID = "ai.branespace.fixture.memory_profile_agent"
_AGENT_PROVIDER_ID = f"{_AGENT_PLUGIN_ID}.run"
_MODEL_PLUGIN_ID = "ai.branespace.fixture.memory_profile_model"
_MODEL_PROVIDER_ID = f"{_MODEL_PLUGIN_ID}.infer"
_MODEL_ID = "fixture:memory-profile-model-v1"

CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"


@dataclass(frozen=True)
class _Fixture:
    memory: _MemoryPlanFixture
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
    agent_activation: ActivatedPluginManifestDigest
    model_activation: ActivatedPluginManifestDigest
    requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor
    recall_plan: PreparedMemoryRecallPlan
    observe_plan: PreparedMemoryObservePlan
    recall_prebinding: tuple[_MemoryRecallPrebindingSelection, ...]
    observe_prebinding: tuple[_MemoryObservePrebindingSelection, ...]
    binding: AgentRunMemoryAwareBinding
    authority_scope: AgentRunMemoryAwareAuthorityScope


def _build_fixture(
    root: Path,
    *,
    with_memory_provider_databases: bool = False,
) -> _Fixture:
    memory = _build_memory_plan_fixture(
        root,
        with_provider_databases=with_memory_provider_databases,
    )
    memory.runtime.close()
    _write_outer_plugins(memory.source_root)
    activate_capability_fixtures(
        memory.app_home, memory.source_root, (_MODEL_PLUGIN_ID, _AGENT_PLUGIN_ID)
    )
    runtime = load_plugin_runtime_providers(
        home=memory.app_home,
        plugin_source_roots=(memory.source_root,),
    )
    with runtime_result_handoff(runtime, owned=True):
        mounted_runtime = mount_plugin_runtime(
            home=memory.app_home,
            loading_result=runtime,
            source_roots=(memory.source_root,),
        )
    with mount_handoff(mounted_runtime):
        return _prepare_profile(memory, runtime, mounted_runtime)


def _prepare_profile(memory, runtime, mounted_runtime) -> _Fixture:
    outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
        home=memory.app_home,
        plugin_source_roots=(memory.source_root,),
        mounted_runtime=mounted_runtime,
        agent_provider_id=_AGENT_PROVIDER_ID,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_id=_MODEL_ID,
    )
    agent_activation = _activation(runtime, _AGENT_PLUGIN_ID)
    model_activation = _activation(runtime, _MODEL_PLUGIN_ID)
    requirement = next(
        item
        for item in runtime.agent_run_memory_aware_requirements
        if item.provider_id == _AGENT_PROVIDER_ID
    )
    current_memory = replace(memory, runtime=runtime)
    recall_source = _prepare_recall_plan(
        current_memory,
        (
            _recall_selection(current_memory, provider_number=1, ordinal=0),
            _recall_selection(current_memory, provider_number=2, ordinal=1, required=False),
        ),
    )
    observe_source = _prepare_observe_plan(
        current_memory,
        (
            _observe_selection(current_memory, provider_number=2, ordinal=0, required=False),
            _observe_selection(current_memory, provider_number=1, ordinal=1),
        ),
    )
    recall_plan = _retarget_recall_plan(recall_source, agent_activation)
    observe_plan = _retarget_observe_plan(observe_source, agent_activation)
    recall_prebinding = tuple(
        _MemoryRecallPrebindingSelection(
            provider_id=participant.selection.provider_id,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency_id=participant.selection.dependency.dependency_id,
        )
        for participant in recall_plan.participants
    )
    observe_prebinding = tuple(
        _MemoryObservePrebindingSelection(
            provider_id=participant.selection.provider_id,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency_id=participant.selection.dependency.dependency_id,
            retention_inference=participant.selection.dependency.retention_inference,
        )
        for participant in observe_plan.participants
    )
    partial = _Fixture(
        memory=current_memory,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        outer_prebinding=outer_prebinding,
        agent_activation=agent_activation,
        model_activation=model_activation,
        requirement=requirement,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
        recall_prebinding=recall_prebinding,
        observe_prebinding=observe_prebinding,
        binding=None,  # type: ignore[arg-type]
        authority_scope=None,  # type: ignore[arg-type]
    )
    binding, authority_scope = _outer_binding(
        partial,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
    )
    return replace(partial, binding=binding, authority_scope=authority_scope)


def _profile_fixture(build=_build_fixture, **options):
    return mounted_fixture(build, **options)


def _write_outer_plugins(source_root: Path) -> None:
    core_models_dir = source_root / "core.models"
    core_models_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CORE_MODELS_MANIFEST, core_models_dir / "plugin.json")
    contract_reference = {
        "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }
    agent_dir = source_root / "memory_profile_agent"
    agent_dir.mkdir(parents=True)
    _write_json(
        agent_dir / "plugin.json",
        _base_manifest(
            plugin_id=_AGENT_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [{"name": "agent.run", "risk_class": "high"}],
                "requires": [MODEL_INFER_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "accepts": [contract_reference],
                    }
                ],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (agent_dir / "runtime.py").write_text(
        f"""async def handle(request, context):
    raise AssertionError("agent handler must not be called")


def register(context):
    context.provide_capability(
        provider_id={_AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
        handler=handle,
    )
    context.declare_agent_run_memory_aware_requirement(
        provider_id={_AGENT_PROVIDER_ID!r},
    )
""",
        encoding="utf-8",
    )

    model_dir = source_root / "memory_profile_model"
    model_dir.mkdir(parents=True)
    _write_json(
        model_dir / "plugin.json",
        _base_manifest(
            plugin_id=_MODEL_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [contract_reference],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (model_dir / "runtime.py").write_text(
        f"""async def handle(request, context):
    raise AssertionError("model handler must not be called")


def register(context):
    context.provide_capability(
        provider_id={_MODEL_PROVIDER_ID!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle,
    )
    context.declare_model_inference_authority(
        provider_id={_MODEL_PROVIDER_ID!r},
        provider_class={PROVIDER_CLASS_DETERMINISTIC_TEST!r},
        data_egress_class={DATA_EGRESS_CLASS_NONE!r},
    )
    context.declare_provider_contract(
        provider_id={_MODEL_PROVIDER_ID!r},
        steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
""",
        encoding="utf-8",
    )


def _retarget_recall_plan(
    source: PreparedMemoryRecallPlan,
    agent_activation: ActivatedPluginManifestDigest,
) -> PreparedMemoryRecallPlan:
    participants: list[PreparedMemoryRecallParticipant] = []
    for participant in source.participants:
        binding = derive_memory_recall_binding(
            caller_activation=agent_activation,
            provider=participant.provider,
            provider_activation=participant.provider_activation,
            provider_contract=participant.provider_contract,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency=participant.selection.dependency,
        )
        participants.append(
            PreparedMemoryRecallParticipant(
                selection=participant.selection,
                caller_activation=agent_activation,
                provider=participant.provider,
                provider_activation=participant.provider_activation,
                provider_contract=participant.provider_contract,
                provider_load_result=participant.provider_load_result,
                handler=participant.handler,
                binding=binding,
                authority_scope=MemoryRecallAuthorityScope.from_binding(binding),
            )
        )
    return PreparedMemoryRecallPlan(
        caller_activation=agent_activation,
        participants=tuple(participants),
    )


def _retarget_observe_plan(
    source: PreparedMemoryObservePlan,
    agent_activation: ActivatedPluginManifestDigest,
) -> PreparedMemoryObservePlan:
    participants: list[PreparedMemoryObserveParticipant] = []
    for participant in source.participants:
        binding = derive_memory_observe_binding(
            caller_activation=agent_activation,
            provider=participant.provider,
            provider_activation=participant.provider_activation,
            provider_contract=participant.provider_contract,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency=participant.selection.dependency,
        )
        participants.append(
            PreparedMemoryObserveParticipant(
                selection=participant.selection,
                caller_activation=agent_activation,
                provider=participant.provider,
                provider_activation=participant.provider_activation,
                provider_contract=participant.provider_contract,
                provider_load_result=participant.provider_load_result,
                handler=participant.handler,
                binding=binding,
                authority_scope=MemoryObserveAuthorityScope.from_binding(binding),
            )
        )
    return PreparedMemoryObservePlan(
        caller_activation=agent_activation,
        participants=tuple(participants),
    )


def _outer_binding(
    fixture: _Fixture,
    *,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    runtime_requirement_digest: str | None = None,
) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=_MODEL_PROVIDER_ID,
        provider_plugin_id=_MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=_MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    binding = AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=fixture.agent_activation.manifest_digest,
        agent_runtime_artifact_revision=fixture.agent_activation.runtime_artifact_revision,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_provider_plugin_id=_MODEL_PLUGIN_ID,
        model_activated_manifest_digest=fixture.model_activation.manifest_digest,
        model_runtime_artifact_revision=fixture.model_activation.runtime_artifact_revision,
        model_provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_data_egress_class=DATA_EGRESS_CLASS_NONE,
        model_connection_type_id=None,
        selected_model_id=_MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=tuple(
            participant.binding for participant in recall_plan.participants
        ),
        memory_observe_bindings=tuple(
            participant.binding for participant in observe_plan.participants
        ),
        runtime_requirement_digest=(
            fixture.requirement.digest
            if runtime_requirement_digest is None
            else runtime_requirement_digest
        ),
    )
    authority_scope = AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )
    return binding, authority_scope


def _new_outer_prebinding(fixture: _Fixture) -> _AgentRunMemoryAwareOuterPrebinding:
    return _prepare_agent_run_memory_aware_outer_prebinding(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        agent_provider_id=_AGENT_PROVIDER_ID,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_id=_MODEL_ID,
    )


def _activation(
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in runtime.activated_manifest_digests if item.plugin_id == plugin_id)


def _recall_begin_arguments(fixture: _Fixture) -> dict[str, object]:
    return {
        "outer_prebinding": fixture.outer_prebinding,
        "selections": fixture.recall_prebinding,
    }


def _observe_begin_arguments(fixture: _Fixture) -> dict[str, object]:
    return {
        "outer_prebinding": fixture.outer_prebinding,
        "selections": fixture.observe_prebinding,
    }


def _begin_recall(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...] | None = None,
) -> _MemoryRecallProfileCallerConstructionClaim:
    return _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=fixture.recall_prebinding if selections is None else selections,
    )


def _begin_observe(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryObservePrebindingSelection, ...] | None = None,
) -> _MemoryObserveProfileCallerConstructionClaim:
    return _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=fixture.observe_prebinding if selections is None else selections,
    )


def _admit_recall(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...] | None = None,
    plan: PreparedMemoryRecallPlan | None = None,
) -> tuple[
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
]:
    exact_selections = fixture.recall_prebinding if selections is None else selections
    exact_plan = fixture.recall_plan if plan is None else plan
    claim = _begin_recall(fixture, selections=exact_selections)
    lease = claim._begin_plan_admission(selections=exact_selections)
    lease._bind_caller_activation(caller_activation=exact_plan.caller_activation)
    for selection in exact_selections:
        lease._claim_selection_once(selection=selection)
    lease._complete(plan=exact_plan)
    return claim, lease


def _admit_observe(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryObservePrebindingSelection, ...] | None = None,
    plan: PreparedMemoryObservePlan | None = None,
) -> tuple[
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
]:
    exact_selections = fixture.observe_prebinding if selections is None else selections
    exact_plan = fixture.observe_plan if plan is None else plan
    claim = _begin_observe(fixture, selections=exact_selections)
    lease = claim._begin_plan_admission(selections=exact_selections)
    lease._bind_caller_activation(caller_activation=exact_plan.caller_activation)
    for selection in exact_selections:
        lease._claim_selection_once(selection=selection)
    lease._complete(plan=exact_plan)
    return claim, lease


def _total_memory_provider_calls(fixture: _Fixture) -> int:
    return sum(
        len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
        for path in fixture.memory.call_logs
    )
