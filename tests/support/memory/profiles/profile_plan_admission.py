from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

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
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_PROVIDER_PLUGIN_ID,
    _write_model_provider,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.providers import plugin as pin_fixtures
from tests.support.plugins.lifecycle import install_enable_activate_plugin

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


@dataclass(frozen=True, slots=True)
class _ProfilePinFixture:
    pin: pin_fixtures._Fixture
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
    agent_activation: ActivatedPluginManifestDigest


def _build_profile_pin_fixture(
    root: Path,
    *,
    include_unrelated_recall_contract: bool = False,
    include_second_memory_provider: bool = False,
    memory_requires_retention_model: bool = False,
) -> _ProfilePinFixture:
    source_root = root / "plugins"
    source_root.mkdir(parents=True, exist_ok=True)
    profile_fixtures._write_outer_plugins(source_root)
    if memory_requires_retention_model:
        _write_model_provider(
            source_root,
            model_call_log=root / "profile-retention-model-calls.log",
        )
    if include_unrelated_recall_contract or memory_requires_retention_model:
        original_write_provider = pin_fixtures._write_memory_provider
        original_install = pin_fixtures.install_enable_activate_plugin
        retention_model_installed = False

        def write_provider_with_unrelated_contract(
            target_root: Path,
            *,
            handler_log: Path,
        ) -> None:
            original_write_provider(target_root, handler_log=handler_log)
            if include_unrelated_recall_contract:
                _add_unrelated_recall_contract(target_root)
            if memory_requires_retention_model:
                _add_memory_retention_model_requirement(target_root)

        def install_with_retention_model(
            app_home: Path,
            plugin_id: str,
            plugin_source_root: Path,
        ) -> None:
            nonlocal retention_model_installed
            if (
                memory_requires_retention_model
                and plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
                and not retention_model_installed
            ):
                original_install(
                    app_home,
                    profile_fixtures._MODEL_PLUGIN_ID,
                    plugin_source_root,
                )
                original_install(
                    app_home,
                    MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                retention_model_installed = True
            original_install(app_home, plugin_id, plugin_source_root)

        with (
            patch.object(
                pin_fixtures,
                "_write_memory_provider",
                side_effect=write_provider_with_unrelated_contract,
            ),
            patch.object(
                pin_fixtures,
                "install_enable_activate_plugin",
                side_effect=install_with_retention_model,
            ),
        ):
            pin = pin_fixtures._build_fixture(root)
    else:
        pin = pin_fixtures._build_fixture(root)
    asyncio.run(pin.mounted_runtime.stop())
    if include_second_memory_provider:
        plan_fixtures._write_provider(pin.source_root, provider_number=2)
        install_enable_activate_plugin(
            pin.app_home,
            plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
            pin.source_root,
        )
    for plugin_id in (
        profile_fixtures._MODEL_PLUGIN_ID,
        profile_fixtures._AGENT_PLUGIN_ID,
    ):
        install_enable_activate_plugin(pin.app_home, plugin_id, pin.source_root)
    runtime = load_plugin_runtime_providers(
        home=pin.app_home,
        plugin_source_roots=(pin.source_root,),
    )
    with runtime_result_handoff(runtime, owned=True):
        mounted_runtime = mount_plugin_runtime(
            home=pin.app_home,
            loading_result=runtime,
            source_roots=(pin.source_root,),
        )
    with mount_handoff(mounted_runtime):
        outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
            home=pin.app_home,
            plugin_source_roots=(pin.source_root,),
            mounted_runtime=mounted_runtime,
            agent_provider_id=profile_fixtures._AGENT_PROVIDER_ID,
            model_provider_id=profile_fixtures._MODEL_PROVIDER_ID,
            model_id=profile_fixtures._MODEL_ID,
        )
        agent_activation = next(
            activation
            for activation in runtime.activated_manifest_digests
            if activation.plugin_id == profile_fixtures._AGENT_PLUGIN_ID
        )
        return _ProfilePinFixture(
            pin=pin,
            runtime=runtime,
            mounted_runtime=mounted_runtime,
            outer_prebinding=outer_prebinding,
            agent_activation=agent_activation,
        )


def _add_unrelated_recall_contract(source_root: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization"
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    package = {
        "contract_id": "memory.recall.fixture_alternative.v1",
        "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
        "semantic_profile": {
            "profile_id": "memory.recall.semantics.fixture_alternative.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "An unrelated valid Recall contract used only as route noise.",
        },
        "request_schema": {
            "schema_id": "memory.recall.request.fixture_alternative.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": "memory.recall.response.fixture_alternative.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }
    manifest["capabilities"]["contracts"] = [package]
    parsed = PluginManifest.from_source_mapping(manifest)
    digest = capability_contract_digest(
        steward_plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        package=parsed.capabilities.contracts[0],
    )
    provision = next(
        item
        for item in manifest["capabilities"]["provides"]
        if item["name"] == MEMORY_RECALL_CAPABILITY_NAME
    )
    provision["contract_references"].append(
        {
            "steward_plugin_id": pin_fixtures.MEMORY_PLUGIN_ID,
            "contract_id": package["contract_id"],
            "contract_digest": digest,
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    runtime_path = plugin_dir / "runtime.py"
    runtime_path.write_text(
        runtime_path.read_text(encoding="utf-8")
        + f"""\n    context.declare_provider_contract(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        steward_plugin_id={pin_fixtures.MEMORY_PLUGIN_ID!r},
        contract_id={package["contract_id"]!r},
        contract_digest={digest!r},
    )
""",
        encoding="utf-8",
    )


def _add_memory_retention_model_requirement(source_root: Path) -> None:
    manifest_path = source_root / "memory_pin_materialization" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    capabilities = manifest["capabilities"]
    capabilities["requires"].append(MODEL_INFER_CAPABILITY_NAME)
    capabilities.setdefault("contract_requirements", []).append(
        {
            "name": MODEL_INFER_CAPABILITY_NAME,
            "accepts": [
                {
                    "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MODEL_INFER_CONTRACT_ID,
                    "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
                }
            ],
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _begin_pin_recall(
    fixture: _ProfilePinFixture,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfilePlanAdmissionLease:
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _begin_pin_observe(
    fixture: _ProfilePinFixture,
    selections: tuple[_MemoryObservePrebindingSelection, ...],
) -> _MemoryObserveProfilePlanAdmissionLease:
    claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _profile_recall_selections(
    fixture: profile_fixtures._Fixture,
    *,
    count: int = 2,
) -> tuple[_MemoryRecallPrebindingSelection, ...]:
    return tuple(
        replace(
            selection,
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        )
        for selection in fixture.recall_prebinding[:count]
    )


def _admit_pin_recall(
    fixture: _ProfilePinFixture,
    scope_id: str,
):
    selections = (
        replace(
            pin_fixtures._recall_selection(scope_id),
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        ),
    )
    return _admit_memory_recall_profile_plan(
        home=fixture.pin.app_home,
        plugin_source_roots=(fixture.pin.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=_begin_pin_recall(fixture, selections),
    )


def _admit_pin_observe(
    fixture: _ProfilePinFixture,
    scope_id: str,
):
    selections = (
        replace(
            pin_fixtures._observe_selection(scope_id),
            participant_ordinal=0,
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        ),
    )
    return _admit_memory_observe_profile_plan(
        home=fixture.pin.app_home,
        plugin_source_roots=(fixture.pin.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=_begin_pin_observe(fixture, selections),
    )
