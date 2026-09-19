from __future__ import annotations

import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.services.extensions.runtime import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
    AgentRunModelRequirementDescriptor,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
)
from branespace.app.services.extensions.runtime.loading import (
    contribution_materialization,
    runtime_loading,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_runtime_artifact_revision,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.example.agent"
MODEL_ONLY_PROVIDER_ID = "ai.example.agent.default"
MEMORY_AWARE_PROVIDER_ID = "ai.example.agent.memory_aware"
MANIFEST_DIGEST = "sha256:" + ("1" * 64)
RUNTIME_ARTIFACT = RuntimeArtifactFile(
    path="fixture_runtime.py",
    executable=False,
    size_bytes=1,
    content_digest="sha256:" + ("2" * 64),
)
RUNTIME_ARTIFACT_REVISION = derive_runtime_artifact_revision(
    plugin_id=PLUGIN_ID,
    artifacts=(RUNTIME_ARTIFACT,),
)
EXPECTED_MEMORY_AWARE_REQUIREMENT_DIGEST = (
    "sha256:769ae39b9eb7adc8e7be07d73cfbf53c88ed620be1c70724b0ebba6383d2a8e2"
)
EXPECTED_MODEL_ONLY_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)


def context_handler(request, context):
    raise AssertionError("provider handler must not be invoked")


def legacy_handler(request):
    raise AssertionError("provider handler must not be invoked")


class AgentRunMemoryAwareRuntimeRequirementTests(unittest.TestCase):
    def test_registration_materializes_only_host_fixed_requirement_values(self) -> None:
        context = registered_agent_context()

        context.declare_agent_run_memory_aware_requirement(
            provider_id=MEMORY_AWARE_PROVIDER_ID,
        )

        self.assertEqual(context.agent_run_model_requirements, ())
        self.assertEqual(len(context.agent_run_memory_aware_requirements), 1)
        requirement = context.agent_run_memory_aware_requirements[0]
        self.assertIsInstance(
            requirement,
            AgentRunMemoryAwareRuntimeRequirementDescriptor,
        )
        self.assertEqual(
            dict(requirement.payload),
            {
                "schema_id": "agent.run.memory_aware.runtime_requirement.v1",
                "schema_version": 1,
                "provider_id": MEMORY_AWARE_PROVIDER_ID,
                "provider_plugin_id": PLUGIN_ID,
                "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                "required_model_role": "agent.run.model_provider",
                "required_model_capability": MODEL_INFER_CAPABILITY_NAME,
                "memory_recall_role": "agent.run.memory_recall_provider",
                "memory_recall_capability": MEMORY_RECALL_CAPABILITY_NAME,
                "memory_recall_minimum_participants": 0,
                "memory_recall_maximum_participants": 64,
                "memory_observe_role": "agent.run.memory_observe_provider",
                "memory_observe_capability": MEMORY_OBSERVE_CAPABILITY_NAME,
                "memory_observe_minimum_participants": 0,
                "memory_observe_maximum_participants": 64,
                "accepted_base_block_registration_attempts": 1,
                "accepted_bound_recall_callback_attempts": 1,
                "accepted_bound_model_callback_attempts": 1,
            },
        )
        self.assertEqual(requirement.digest, EXPECTED_MEMORY_AWARE_REQUIREMENT_DIGEST)

    def test_registration_rejects_invalid_provider_handler_and_profile(self) -> None:
        missing = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        with self.assertRaisesRegex(CapabilityRegistrationError, "not registered exactly once"):
            missing.declare_agent_run_memory_aware_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
            )

        cases = (
            (registered_agent_context(risk_class="medium"), "risk class must be high"),
            (registered_agent_context(handler=None), "exactly one handler"),
            (registered_agent_context(handler=legacy_handler), "must accept context"),
        )
        for context, expected_detail in cases:
            with (
                self.subTest(expected_detail=expected_detail),
                self.assertRaisesRegex(CapabilityRegistrationError, expected_detail),
            ):
                context.declare_agent_run_memory_aware_requirement(
                    provider_id=MEMORY_AWARE_PROVIDER_ID,
                )

        with self.assertRaisesRegex(CapabilityRegistrationError, "profile is not supported"):
            registered_agent_context().declare_agent_run_memory_aware_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
                execution_profile="agent.run.unsupported.v1",
            )

    def test_registration_rejects_both_requirement_families_in_either_order(self) -> None:
        model_first = registered_agent_context()
        model_first.declare_agent_run_model_requirement(
            provider_id=MEMORY_AWARE_PROVIDER_ID,
            execution_profile=AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "model-only"):
            model_first.declare_agent_run_memory_aware_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
            )

        memory_first = registered_agent_context()
        memory_first.declare_agent_run_memory_aware_requirement(
            provider_id=MEMORY_AWARE_PROVIDER_ID,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "Memory-aware"):
            memory_first.declare_agent_run_model_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
                execution_profile=AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
            )

        profile_isolation = registered_agent_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "profile is not supported"):
            profile_isolation.declare_agent_run_model_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
                execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            )
        self.assertEqual(profile_isolation.agent_run_model_requirements, ())

    def test_loading_appends_and_publishes_distinct_requirement_families(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(
                context,
                provider_id=MODEL_ONLY_PROVIDER_ID,
            )
            context.declare_agent_run_model_requirement(
                provider_id=MODEL_ONLY_PROVIDER_ID,
                execution_profile=AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
            )
            register_agent_provider(context)
            context.declare_agent_run_memory_aware_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
            )

        loaded = load_contribution(register=register)

        self.assertEqual(len(loaded), 16)
        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(loaded[8]), 1)
        self.assertEqual(loaded[8][0].digest, EXPECTED_MODEL_ONLY_REQUIREMENT_DIGEST)
        self.assertEqual(len(loaded[12]), 1)
        self.assertEqual(
            loaded[12][0].digest,
            EXPECTED_MEMORY_AWARE_REQUIREMENT_DIGEST,
        )
        self.assertEqual(loaded[1].required_capabilities, (MODEL_INFER_CAPABILITY_NAME,))

        snapshot = load_runtime_snapshot(register=register)

        self.assertEqual(snapshot.agent_run_model_requirements, loaded[8])
        self.assertEqual(snapshot.agent_run_memory_aware_requirements, loaded[12])
        self.assertTrue(
            snapshot.active_capabilities.plugin_requires(
                PLUGIN_ID,
                MODEL_INFER_CAPABILITY_NAME,
            )
        )
        self.assertFalse(
            snapshot.active_capabilities.plugin_requires(
                PLUGIN_ID,
                MEMORY_RECALL_CAPABILITY_NAME,
            )
        )
        self.assertFalse(
            snapshot.active_capabilities.plugin_requires(
                PLUGIN_ID,
                MEMORY_OBSERVE_CAPABILITY_NAME,
            )
        )
        self.assertEqual(
            snapshot.active_capabilities.providers_for(MEMORY_RECALL_CAPABILITY_NAME),
            (),
        )
        self.assertEqual(
            snapshot.active_capabilities.providers_for(MEMORY_OBSERVE_CAPABILITY_NAME),
            (),
        )

    def test_loading_requires_current_artifact_and_global_model_infer_only(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context.declare_agent_run_memory_aware_requirement(
                provider_id=MEMORY_AWARE_PROVIDER_ID,
            )

        missing_artifact = load_contribution(
            register=register,
            runtime_artifact_revision=None,
        )
        assert_failed_provider_validation(
            missing_artifact,
            "requires declared activated runtime artifacts",
        )

        missing_artifact_set = load_contribution(
            register=register,
            declared_runtime_artifacts=(),
        )
        assert_failed_provider_validation(
            missing_artifact_set,
            "requires declared activated runtime artifacts",
        )

        missing_model_requirement = load_contribution(
            register=register,
            requires=(),
        )
        assert_failed_provider_validation(
            missing_model_requirement,
            "does not require model.infer",
        )

    def test_loading_rejects_missing_or_forged_dual_family_declarations(self) -> None:
        def missing(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)

        missing_loaded = load_contribution(register=missing)
        assert_failed_provider_validation(missing_loaded, MEMORY_AWARE_PROVIDER_ID)

        def forged_dual(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._agent_run_model_requirements.append(
                AgentRunModelRequirementDescriptor(
                    provider_id=MEMORY_AWARE_PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    execution_profile=(AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE),
                )
            )
            context._agent_run_memory_aware_requirements.append(exact_memory_requirement())

        forged_loaded = load_contribution(register=forged_dual)
        assert_failed_provider_validation(
            forged_loaded,
            "both model-only and Memory-aware requirements",
        )

    def test_loading_rematerializes_and_rejects_malformed_or_forged_requirement(self) -> None:
        def malformed(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._agent_run_memory_aware_requirements.append(object())

        malformed_loaded = load_contribution(register=malformed)
        assert_failed_provider_validation(
            malformed_loaded,
            "malformed agent run Memory-aware requirement",
        )

        def forged(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            requirement = exact_memory_requirement()
            object.__setattr__(
                requirement,
                "memory_recall_capability",
                "memory.forged",
            )
            context._agent_run_memory_aware_requirements.append(requirement)

        forged_loaded = load_contribution(register=forged)
        assert_failed_provider_validation(
            forged_loaded,
            "payload or digest does not match",
        )


def registered_agent_context(
    *,
    risk_class: str = "high",
    handler: Callable[..., object] | None = context_handler,
) -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    register_agent_provider(
        context,
        risk_class=risk_class,
        handler=handler,
    )
    return context


def register_agent_provider(
    context: RuntimeRegistrationContext,
    *,
    provider_id: str = MEMORY_AWARE_PROVIDER_ID,
    risk_class: str = "high",
    handler: Callable[..., object] | None = context_handler,
) -> None:
    context.provide_capability(
        provider_id=provider_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class=risk_class,
        handler=handler,
    )


def exact_memory_requirement() -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    return AgentRunMemoryAwareRuntimeRequirementDescriptor(
        provider_id=MEMORY_AWARE_PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
    )


def load_contribution(
    *,
    register: Callable[[RuntimeRegistrationContext], None],
    requires: tuple[str, ...] = (MODEL_INFER_CAPABILITY_NAME,),
    runtime_artifact_revision: str | None = RUNTIME_ARTIFACT_REVISION,
    declared_runtime_artifacts: tuple[str, ...] = (RUNTIME_ARTIFACT.path,),
):
    activated = activated_manifest(
        requires=requires,
        runtime_artifact_revision=runtime_artifact_revision,
        declared_runtime_artifacts=declared_runtime_artifacts,
    )

    def run_entrypoint(entrypoint, *, manifest_path, context, **kwargs):
        register(context)
        return object()

    stage = runtime_artifact_stage(
        artifacts=(RUNTIME_ARTIFACT,) if declared_runtime_artifacts else (),
    )
    with (
        patch.object(runtime_loading, "run_runtime_entrypoint", side_effect=run_entrypoint),
        patch.object(
            runtime_loading,
            "snapshot_plugin_runtime_artifact_stage",
            return_value=stage,
        ),
        patch.object(
            runtime_loading,
            "verify_plugin_runtime_artifact_stage",
            return_value=stage,
        ),
        patch.object(
            contribution_materialization,
            "runtime_handler_origin_error",
            return_value=None,
        ),
    ):
        return runtime_loading.load_runtime_contribution(
            activated,
            app_home=Path("/unused"),
        )


def load_runtime_snapshot(
    *,
    register: Callable[[RuntimeRegistrationContext], None],
):
    activated = activated_manifest(
        requires=(MODEL_INFER_CAPABILITY_NAME,),
        runtime_artifact_revision=RUNTIME_ARTIFACT_REVISION,
        declared_runtime_artifacts=(RUNTIME_ARTIFACT.path,),
    )
    discovery = SimpleNamespace(
        records=(SimpleNamespace(manifest=activated.manifest),),
        errors=(),
        conflicts=(),
    )

    def run_entrypoint(entrypoint, *, manifest_path, context, **kwargs):
        register(context)
        return object()

    stage = runtime_artifact_stage()
    with (
        patch.object(runtime_loading, "discover_source_plugins", return_value=discovery),
        patch.object(runtime_loading, "lifecycle_records_for_home", return_value=((), None)),
        patch.object(runtime_loading, "activation_statuses_for_home", return_value=({}, None)),
        patch.object(runtime_loading, "discover_activation_manifest_candidates", return_value=()),
        patch.object(
            runtime_loading,
            "currently_activated_plugin_manifests",
            return_value=(activated,),
        ),
        patch.object(runtime_loading, "run_runtime_entrypoint", side_effect=run_entrypoint),
        patch.object(
            runtime_loading,
            "snapshot_plugin_runtime_artifact_stage",
            return_value=stage,
        ),
        patch.object(
            runtime_loading,
            "verify_plugin_runtime_artifact_stage",
            return_value=stage,
        ),
        patch.object(
            contribution_materialization,
            "runtime_handler_origin_error",
            return_value=None,
        ),
    ):
        return runtime_loading.load_plugin_runtime_providers(
            home=Path("/unused"),
            plugin_source_roots=(Path("/fixture/plugins"),),
        )


def activated_manifest(
    *,
    requires: tuple[str, ...],
    runtime_artifact_revision: str | None,
    declared_runtime_artifacts: tuple[str, ...],
) -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Memory-aware agent fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:register"},
            "runtime_artifacts": list(declared_runtime_artifacts),
            "capabilities": {
                "provides": [
                    {"name": AGENT_RUN_CAPABILITY_NAME, "risk_class": "high"},
                ],
                "requires": list(requires),
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )
    return ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=runtime_artifact_revision,
    )


def runtime_artifact_stage(
    *,
    artifacts: tuple[RuntimeArtifactFile, ...] = (RUNTIME_ARTIFACT,),
):
    return PluginRuntimeArtifactSnapshot(
        plugin_id=PLUGIN_ID,
        root_path=Path("/fixture/runtime-artifact"),
        artifacts=artifacts,
        runtime_artifact_revision=RUNTIME_ARTIFACT_REVISION,
        contents=tuple((artifact.path, b"x") for artifact in artifacts),
    )


def assert_failed_provider_validation(loaded, expected_detail: str) -> None:
    plugin_result = loaded[0]
    if plugin_result.state is not PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION:
        raise AssertionError(
            f"expected failed provider validation, got {plugin_result.state}: "
            f"{plugin_result.detail}"
        )
    if expected_detail not in plugin_result.detail:
        raise AssertionError(
            f"expected {expected_detail!r} in provider validation detail {plugin_result.detail!r}"
        )
    if len(loaded) != 16:
        raise AssertionError(f"expected appended 16-item loader tuple, got {len(loaded)}")
    if loaded[1] is not None or any(value != () for value in loaded[2:]):
        raise AssertionError("failed plugin contribution was not discarded atomically")


if __name__ == "__main__":
    unittest.main()
