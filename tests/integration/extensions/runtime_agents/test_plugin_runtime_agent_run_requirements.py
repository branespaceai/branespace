from __future__ import annotations

import unittest
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
    ActivatedPluginManifestDigest,
    AgentRunModelRequirementDescriptor,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.example.agent"
PROVIDER_ID = "ai.example.agent.default"
SECOND_PROVIDER_ID = "ai.example.agent.second"
PROFILE = AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE
MANIFEST_DIGEST = "sha256:" + ("1" * 64)
EXPECTED_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)


def context_handler(request, context):
    raise AssertionError("provider handler must not be invoked")


def legacy_handler(request):
    raise AssertionError("provider handler must not be invoked")


class AgentRunModelRequirementTests(unittest.TestCase):
    def test_registration_materializes_exact_closed_requirement_and_digest(self) -> None:
        context = registered_agent_context()

        context.declare_agent_run_model_requirement(
            provider_id=PROVIDER_ID,
            execution_profile=PROFILE,
        )

        self.assertEqual(len(context.agent_run_model_requirements), 1)
        requirement = context.agent_run_model_requirements[0]
        self.assertEqual(
            dict(requirement.payload),
            {
                "schema_id": "agent.run.runtime_requirement.v1",
                "schema_version": 1,
                "provider_id": PROVIDER_ID,
                "provider_plugin_id": PLUGIN_ID,
                "execution_profile": PROFILE,
                "required_model_role": "agent.run.model_provider",
                "required_capability": MODEL_INFER_CAPABILITY_NAME,
                "accepted_bound_model_callback_attempts": 1,
            },
        )
        self.assertEqual(requirement.digest, EXPECTED_REQUIREMENT_DIGEST)

    def test_registration_rejects_missing_or_non_agent_provider(self) -> None:
        missing = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        with self.assertRaisesRegex(CapabilityRegistrationError, "not registered exactly once"):
            missing.declare_agent_run_model_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        non_agent = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        non_agent.provide_capability(
            provider_id=PROVIDER_ID,
            capability_name="browser.navigate",
            risk_class="high",
            handler=context_handler,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "must provide agent.run"):
            non_agent.declare_agent_run_model_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

    def test_registration_rejects_low_risk_missing_or_legacy_handler(self) -> None:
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
                context.declare_agent_run_model_requirement(
                    provider_id=PROVIDER_ID,
                    execution_profile=PROFILE,
                )

    def test_registration_rejects_unsupported_profile_and_duplicate(self) -> None:
        context = registered_agent_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "profile is not supported"):
            context.declare_agent_run_model_requirement(
                provider_id=PROVIDER_ID,
                execution_profile="agent.run.unsupported.v1",
            )

        context.declare_agent_run_model_requirement(
            provider_id=PROVIDER_ID,
            execution_profile=PROFILE,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            context.declare_agent_run_model_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

    def test_registration_accepts_all_live_single_move_profiles_for_one_provider(self) -> None:
        context = registered_agent_context()

        profiles = (
            AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )
        for profile in profiles:
            context.declare_agent_run_model_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=profile,
            )

        self.assertEqual(
            tuple(
                requirement.execution_profile
                for requirement in context.agent_run_model_requirements
            ),
            profiles,
        )

    def test_registration_rejects_retired_artifact_authoring_profiles(self) -> None:
        context = registered_agent_context()

        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        ):
            with (
                self.subTest(profile=profile),
                self.assertRaisesRegex(CapabilityRegistrationError, "profile is not supported"),
            ):
                context.declare_agent_run_model_requirement(
                    provider_id=PROVIDER_ID,
                    execution_profile=profile,
                )

    def test_loading_rejects_privately_staged_retired_profile(self) -> None:
        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        ):
            with self.subTest(profile=profile):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    profile: str = profile,
                ) -> None:
                    register_agent_provider(context)
                    context._agent_run_model_requirements.append(
                        AgentRunModelRequirementDescriptor(
                            provider_id=PROVIDER_ID,
                            provider_plugin_id=PLUGIN_ID,
                            execution_profile=profile,
                        )
                    )

                loaded = load_contribution(register=register)

                assert_failed_provider_validation(
                    loaded,
                    "execution profile is unavailable for live registration",
                )

    def test_loading_accepts_all_live_single_move_profiles_for_one_provider(self) -> None:
        profiles = (
            AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )

        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            for profile in profiles:
                context.declare_agent_run_model_requirement(
                    provider_id=PROVIDER_ID,
                    execution_profile=profile,
                )

        loaded = load_contribution(register=register)

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            tuple(requirement.execution_profile for requirement in loaded[8]),
            profiles,
        )

    def test_loading_stages_and_publishes_exact_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            declare_agent_requirement(context)

        loaded = load_contribution(register=register)

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertIsNotNone(loaded[1])
        self.assertEqual(len(loaded[8]), 1)
        self.assertEqual(loaded[8][0].digest, EXPECTED_REQUIREMENT_DIGEST)

        snapshot = load_runtime_snapshot(register=register)

        self.assertEqual(snapshot.agent_run_model_requirements, loaded[8])
        self.assertEqual(
            snapshot.active_capabilities.providers_for(AGENT_RUN_CAPABILITY_NAME),
            (PROVIDER_ID,),
        )
        self.assertEqual(
            snapshot.activated_manifest_digests,
            (
                ActivatedPluginManifestDigest(
                    plugin_id=PLUGIN_ID,
                    manifest_digest=MANIFEST_DIGEST,
                ),
            ),
        )
        with self.assertRaises(FrozenInstanceError):
            snapshot.activated_manifest_digests = ()
        with self.assertRaises(FrozenInstanceError):
            snapshot.activated_manifest_digests[0].manifest_digest = "changed"

    def test_loading_accepts_every_exact_agent_provider_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            declare_agent_requirement(context)
            register_agent_provider(context, provider_id=SECOND_PROVIDER_ID)
            declare_agent_requirement(context, provider_id=SECOND_PROVIDER_ID)

        loaded = load_contribution(register=register)

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            tuple(requirement.provider_id for requirement in loaded[8]),
            (PROVIDER_ID, SECOND_PROVIDER_ID),
        )

    def test_loading_preserves_non_agent_provider_behavior(self) -> None:
        def register_mixed(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            declare_agent_requirement(context)
            context.provide_capability(
                provider_id="ai.example.browser.default",
                capability_name="browser.navigate",
                risk_class="low",
                handler=legacy_handler,
            )

        mixed = load_contribution(
            register=register_mixed,
            provides=(
                (AGENT_RUN_CAPABILITY_NAME, "high"),
                ("browser.navigate", "low"),
            ),
        )
        self.assertIs(mixed[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(mixed[8]), 1)

        def register_non_agent(context: RuntimeRegistrationContext) -> None:
            context.provide_capability(
                provider_id="ai.example.browser.default",
                capability_name="browser.navigate",
                risk_class="low",
                handler=legacy_handler,
            )

        non_agent = load_contribution(
            register=register_non_agent,
            provides=(("browser.navigate", "low"),),
        )
        self.assertIs(non_agent[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(non_agent[8], ())

    def test_loading_rejects_low_risk_agent_provider(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context, risk_class="medium")

        loaded = load_contribution(
            register=register,
            provides=((AGENT_RUN_CAPABILITY_NAME, "medium"),),
        )

        assert_failed_provider_validation(loaded, "risk class must be high")

    def test_loading_rejects_missing_or_non_context_aware_handler(self) -> None:
        cases = (
            (None, "exactly one matching handler"),
            (legacy_handler, "handler must accept context"),
        )
        for handler, expected_detail in cases:
            with self.subTest(expected_detail=expected_detail):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    handler: Callable[..., object] | None = handler,
                ) -> None:
                    register_agent_provider(context, handler=handler)

                loaded = load_contribution(register=register)
                assert_failed_provider_validation(loaded, expected_detail)

    def test_loading_rejects_duplicate_matching_handler(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._provider_handlers.append(context._provider_handlers[0])
            context._agent_run_model_requirements.append(exact_requirement())

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "exactly one same-plugin agent.run handler")

    def test_loading_rejects_forged_context_aware_handler_metadata(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context, handler=legacy_handler)
            object.__setattr__(context._provider_handlers[0], "accepts_context", True)
            context._agent_run_model_requirements.append(exact_requirement())

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "handler must accept context")

    def test_loading_rejects_manifest_without_model_infer_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            declare_agent_requirement(context)

        loaded = load_contribution(register=register, requires=())

        assert_failed_provider_validation(loaded, "does not require model.infer")

    def test_loading_rejects_missing_requirement_for_any_agent_provider(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            declare_agent_requirement(context)
            register_agent_provider(context, provider_id=SECOND_PROVIDER_ID)

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, SECOND_PROVIDER_ID)

    def test_loading_rejects_duplicate_staged_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            requirement = exact_requirement()
            context._agent_run_model_requirements.extend((requirement, requirement))

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "already declared")

    def test_loading_rejects_stale_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._agent_run_model_requirements.append(
                exact_requirement(provider_id="ai.example.agent.stale")
            )

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "no unique same-plugin provider")

    def test_loading_rejects_mismatched_plugin_or_capability(self) -> None:
        def mismatched_plugin(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._agent_run_model_requirements.append(
                exact_requirement(plugin_id="ai.example.other")
            )

        loaded = load_contribution(register=mismatched_plugin)
        assert_failed_provider_validation(loaded, "plugin id does not match")

        def mismatched_capability(context: RuntimeRegistrationContext) -> None:
            context.provide_capability(
                provider_id=PROVIDER_ID,
                capability_name="browser.navigate",
                risk_class="high",
                handler=context_handler,
            )
            context._agent_run_model_requirements.append(exact_requirement())

        loaded = load_contribution(
            register=mismatched_capability,
            provides=(("browser.navigate", "high"),),
        )
        assert_failed_provider_validation(loaded, "must provide agent.run")

    def test_loading_rejects_malformed_or_forged_requirement(self) -> None:
        def malformed(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            context._agent_run_model_requirements.append(object())

        loaded = load_contribution(register=malformed)
        assert_failed_provider_validation(loaded, "malformed agent run model requirement")

        def forged(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            requirement = exact_requirement()
            object.__setattr__(requirement, "required_capability", "browser.navigate")
            context._agent_run_model_requirements.append(requirement)

        loaded = load_contribution(register=forged)
        assert_failed_provider_validation(loaded, "payload or digest does not match")

    def test_loading_rejects_unsupported_direct_requirement_as_provider_validation(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_agent_provider(context)
            AgentRunModelRequirementDescriptor(
                provider_id=PROVIDER_ID,
                provider_plugin_id=PLUGIN_ID,
                execution_profile="agent.run.unsupported.v1",
            )

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "execution_profile")


def registered_agent_context(
    *,
    risk_class: str = "high",
    handler: Callable[..., object] | None = context_handler,
) -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    register_agent_provider(context, risk_class=risk_class, handler=handler)
    return context


def register_agent_provider(
    context: RuntimeRegistrationContext,
    *,
    provider_id: str = PROVIDER_ID,
    risk_class: str = "high",
    handler: Callable[..., object] | None = context_handler,
) -> None:
    context.provide_capability(
        provider_id=provider_id,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class=risk_class,
        handler=handler,
    )


def declare_agent_requirement(
    context: RuntimeRegistrationContext,
    *,
    provider_id: str = PROVIDER_ID,
) -> None:
    context.declare_agent_run_model_requirement(
        provider_id=provider_id,
        execution_profile=PROFILE,
    )


def exact_requirement(
    *,
    provider_id: str = PROVIDER_ID,
    plugin_id: str = PLUGIN_ID,
) -> AgentRunModelRequirementDescriptor:
    return AgentRunModelRequirementDescriptor(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        execution_profile=PROFILE,
    )


def load_contribution(
    *,
    register: Callable[[RuntimeRegistrationContext], None],
    provides: tuple[tuple[str, str], ...] = ((AGENT_RUN_CAPABILITY_NAME, "high"),),
    requires: tuple[str, ...] = (MODEL_INFER_CAPABILITY_NAME,),
):
    activated = activated_manifest(provides=provides, requires=requires)

    def run_entrypoint(entrypoint, *, manifest_path, context):
        register(context)

    with patch.object(runtime_loading, "run_runtime_entrypoint", side_effect=run_entrypoint):
        return runtime_loading.load_runtime_contribution(activated)


def load_runtime_snapshot(
    *,
    register: Callable[[RuntimeRegistrationContext], None],
):
    activated = activated_manifest(
        provides=((AGENT_RUN_CAPABILITY_NAME, "high"),),
        requires=(MODEL_INFER_CAPABILITY_NAME,),
    )
    discovery = SimpleNamespace(
        records=(SimpleNamespace(manifest=activated.manifest),),
        errors=(),
        conflicts=(),
    )

    def run_entrypoint(entrypoint, *, manifest_path, context):
        register(context)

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
    ):
        return runtime_loading.load_plugin_runtime_providers(
            home=Path("/unused"),
            plugin_source_roots=(Path("/fixture/plugins"),),
        )


def activated_manifest(
    *,
    provides: tuple[tuple[str, str], ...],
    requires: tuple[str, ...],
) -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Agent fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:register"},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": risk_class}
                    for capability_name, risk_class in provides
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
    if loaded[1] is not None or any(value != () for value in loaded[2:]):
        raise AssertionError("failed plugin contribution was not discarded atomically")


if __name__ == "__main__":
    unittest.main()
