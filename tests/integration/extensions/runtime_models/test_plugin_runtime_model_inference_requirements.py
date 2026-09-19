from __future__ import annotations

import unittest
from collections.abc import Callable
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadState,
    RuntimeRegistrationContext,
)
from branespace.app.services.extensions.runtime.loading import (
    contribution_publication,
    queries,
    runtime_loading,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.branespace.fixture.composite"
PROVIDER_ID = "ai.branespace.fixture.composite.default"
SECOND_PROVIDER_ID = "ai.branespace.fixture.composite.second"
PROFILE = MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE


def context_handler(request, context):
    raise AssertionError("provider handler must not be invoked")


def legacy_handler(request):
    raise AssertionError("provider handler must not be invoked")


def inference_options_resolver(query: object, context: object) -> dict[str, object]:
    return {
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "options": [
            {
                "model_id": "fixture-inference-1",
                "availability": "available",
                "resolved_target": None,
            }
        ],
    }


class ModelInferenceDownstreamRequirementTests(unittest.TestCase):
    def test_model_infer_provider_options_are_optional_and_plugin_owned(self) -> None:
        context = registered_model_context()

        self.assertEqual(context.model_provider_option_resolvers, ())
        context.declare_model_provider_options(
            provider_id=PROVIDER_ID,
            resolver=inference_options_resolver,
        )

        self.assertEqual(len(context.model_provider_option_resolvers), 1)
        reference = context.model_provider_option_resolvers[0]
        self.assertIs(type(reference), ModelProviderOptionsResolverReference)
        self.assertEqual(reference.provider_id, PROVIDER_ID)
        self.assertEqual(reference.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(reference.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertEqual(
            reference.resolve(object(), object()),
            inference_options_resolver(object(), object()),
        )

    def test_registration_collects_closed_downstream_requirement(self) -> None:
        context = registered_model_context()

        context.declare_model_inference_downstream_requirement(
            provider_id=PROVIDER_ID,
            execution_profile=PROFILE,
        )

        self.assertEqual(len(context.model_inference_downstream_requirements), 1)
        requirement = context.model_inference_downstream_requirements[0]
        self.assertEqual(requirement.provider_id, PROVIDER_ID)
        self.assertEqual(requirement.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(requirement.role, MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE)
        self.assertEqual(requirement.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(requirement.required, True)
        self.assertEqual(requirement.execution_profile, PROFILE)

    def test_descriptor_rejects_every_open_contract_field(self) -> None:
        invalid_fields = (
            (
                "execution_profile",
                "model.infer.composite.unknown.v1",
                "profile is not supported",
            ),
            ("role", "model.infer.other", "role must be model.infer"),
            (
                "capability_name",
                "model.chat.infer",
                "capability_name must be model.infer",
            ),
            ("required", False, "requirement is required"),
        )
        for field_name, field_value, expected_detail in invalid_fields:
            with self.subTest(field_name=field_name):
                values = {
                    "provider_id": PROVIDER_ID,
                    "provider_plugin_id": PLUGIN_ID,
                    "execution_profile": PROFILE,
                }
                values[field_name] = field_value
                with self.assertRaisesRegex(ValueError, expected_detail):
                    ModelInferenceDownstreamProviderRequirementDescriptor(**values)

    def test_registration_rejects_missing_or_non_model_provider(self) -> None:
        missing = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        with self.assertRaisesRegex(CapabilityRegistrationError, "not registered exactly once"):
            missing.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        non_model = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        non_model.provide_capability(
            provider_id=PROVIDER_ID,
            capability_name="browser.navigate",
            risk_class="high",
            handler=context_handler,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "must provide model.infer"):
            non_model.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

    def test_registration_rejects_missing_or_legacy_handler(self) -> None:
        handlerless = registered_model_context(handler=None)
        with self.assertRaisesRegex(CapabilityRegistrationError, "exactly one handler"):
            handlerless.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        legacy = registered_model_context(handler=legacy_handler)
        with self.assertRaisesRegex(CapabilityRegistrationError, "must accept context"):
            legacy.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

    def test_registration_rejects_unknown_profile_and_duplicate(self) -> None:
        context = registered_model_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "profile is not supported"):
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile="model.infer.composite.unknown.v1",
            )

        context.declare_model_inference_downstream_requirement(
            provider_id=PROVIDER_ID,
            execution_profile=PROFILE,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

    def test_loading_carries_and_publishes_valid_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            declare_composite_authority(context)
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        loaded = load_contribution(register=register)
        (
            plugin_result,
            active_plugin,
            providers,
            handlers,
            authorities,
            requirements,
            hooks,
            hook_handlers,
            agent_requirements,
            model_embedding_authorities,
            model_provider_option_resolvers,
            memory_active_generation_pin_resolvers,
            agent_run_memory_aware_requirements,
            computer_provider_runtime_facets,
            model_embedding_runtime_artifact_facets,
            relevance_provider_runtime_facets,
        ) = loaded

        self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
        self.assertIsNotNone(active_plugin)
        self.assertEqual(len(requirements), 1)
        self.assertEqual(requirements[0].provider_id, PROVIDER_ID)
        self.assertEqual(agent_requirements, ())
        self.assertEqual(model_embedding_authorities, ())
        self.assertEqual(model_provider_option_resolvers, ())
        self.assertEqual(memory_active_generation_pin_resolvers, ())
        self.assertEqual(agent_run_memory_aware_requirements, ())
        self.assertEqual(computer_provider_runtime_facets, ())
        self.assertEqual(model_embedding_runtime_artifact_facets, ())
        self.assertEqual(relevance_provider_runtime_facets, ())

        contribution = contribution_publication.RuntimeContribution(
            plugin_result=plugin_result,
            active_plugin=active_plugin,
            provider_descriptors=providers,
            provider_handlers=handlers,
            model_inference_authorities=authorities,
            model_inference_downstream_requirements=requirements,
            app_lifecycle_hook_descriptors=hooks,
            app_lifecycle_hook_handlers=hook_handlers,
        )
        published = contribution_publication.publish_runtime_contributions(
            plugin_results=[plugin_result],
            active_plugins=(active_plugin,),
            contributions=[contribution],
        )

        self.assertEqual(published[4], requirements)
        self.assertEqual(published[9], model_embedding_authorities)
        self.assertEqual(published[10], model_provider_option_resolvers)
        self.assertEqual(published[11], memory_active_generation_pin_resolvers)
        self.assertEqual(published[12], agent_run_memory_aware_requirements)
        loading_result = queries.PluginRuntimeLoadingResult(
            plugin_results=tuple(published[0]),
            active_capabilities=published[1],
            provider_handlers=published[2],
            model_inference_authorities=published[3],
            model_inference_downstream_requirements=published[4],
            app_lifecycle_hooks=published[5],
            app_lifecycle_hook_handlers=published[6],
            model_embedding_authorities=published[9],
            model_provider_option_resolvers=published[10],
            memory_active_generation_pin_resolvers=published[11],
            agent_run_memory_aware_requirements=published[12],
        )
        self.assertEqual(
            loading_result.model_inference_downstream_requirements,
            requirements,
        )

    def test_loading_rejects_requirement_without_composite_authority(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        loaded = load_contribution(
            register=register,
            supply_missing_model_authorities=False,
        )

        assert_failed_provider_validation(
            loaded,
            "lacks a model inference authority declaration",
        )

    def test_loading_rejects_requirement_with_local_authority_classification(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            context.declare_model_inference_authority(
                provider_id=PROVIDER_ID,
                provider_class="local_runtime",
                data_egress_class="local_process",
            )
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "must be composite_model/delegated")

    def test_loading_rejects_composite_authority_without_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            declare_composite_authority(context)

        loaded = load_contribution(register=register, requires=())

        assert_failed_provider_validation(loaded, "lacks a downstream requirement")

    def test_loading_rejects_declaration_when_manifest_does_not_require_model(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        loaded = load_contribution(register=register, requires=())

        assert_failed_provider_validation(loaded, "does not require model.infer")
        self.assertEqual(loaded[5], ())

    def test_loading_rejects_self_requiring_provider_without_declaration(self) -> None:
        loaded = load_contribution(register=register_model_provider)

        assert_failed_provider_validation(loaded, "lacks required downstream declaration")

    def test_loading_rejects_each_self_requiring_provider_without_declaration(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            register_model_provider(context, provider_id=SECOND_PROVIDER_ID)
            context.declare_model_inference_downstream_requirement(
                provider_id=PROVIDER_ID,
                execution_profile=PROFILE,
            )

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, SECOND_PROVIDER_ID)

    def test_loading_preserves_ordinary_model_provider_without_self_requirement(self) -> None:
        loaded = load_contribution(register=register_model_provider, requires=())

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(loaded[5], ())
        self.assertEqual(loaded[10], ())

    def test_loading_carries_optional_model_infer_provider_options(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            context.declare_model_provider_options(
                provider_id=PROVIDER_ID,
                resolver=inference_options_resolver,
            )

        loaded = load_contribution(register=register, requires=())

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(loaded[10]), 1)
        reference = loaded[10][0]
        self.assertEqual(reference.provider_id, PROVIDER_ID)
        self.assertEqual(reference.provider_plugin_id, PLUGIN_ID)
        self.assertEqual(reference.capability_name, MODEL_INFER_CAPABILITY_NAME)

    def test_loading_rejects_malformed_staged_requirement_type(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            context._model_inference_downstream_requirements.append(object())

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(
            loaded,
            "malformed model inference downstream requirement",
        )

    def test_loading_revalidates_every_staged_contract_field(self) -> None:
        invalid_fields = (
            ("execution_profile", "model.infer.composite.unknown.v1"),
            ("role", "model.infer.other"),
            ("capability_name", "model.chat.infer"),
            ("required", False),
        )
        for field_name, field_value in invalid_fields:
            with self.subTest(field_name=field_name):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    field_name: str = field_name,
                    field_value: object = field_value,
                ) -> None:
                    register_model_provider(context)
                    context._model_inference_downstream_requirements.append(
                        forged_requirement(**{field_name: field_value})
                    )

                loaded = load_contribution(register=register)
                assert_failed_provider_validation(
                    loaded,
                    "invalid model inference downstream requirement",
                )

    def test_loading_classifies_direct_invalid_descriptor_as_provider_validation(self) -> None:
        invalid_fields = (
            (
                "execution_profile",
                "model.infer.composite.unknown.v1",
                "profile is not supported",
            ),
            ("role", "model.infer.other", "role must be model.infer"),
            (
                "capability_name",
                "model.chat.infer",
                "capability_name must be model.infer",
            ),
            ("required", False, "requirement is required"),
        )
        for field_name, field_value, expected_detail in invalid_fields:
            with self.subTest(field_name=field_name):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    field_name: str = field_name,
                    field_value: object = field_value,
                ) -> None:
                    values = {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PLUGIN_ID,
                        "execution_profile": PROFILE,
                    }
                    values[field_name] = field_value
                    ModelInferenceDownstreamProviderRequirementDescriptor(**values)

                loaded = load_contribution(register=register)
                assert_failed_provider_validation(loaded, expected_detail)

    def test_loading_rejects_staged_wrong_plugin_or_missing_provider(self) -> None:
        staged_values = (
            ({"provider_plugin_id": "ai.branespace.fixture.other"}, "plugin id"),
            ({"provider_id": "ai.branespace.fixture.missing"}, "no unique same-plugin"),
        )
        for updates, expected_detail in staged_values:
            with self.subTest(updates=updates):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    updates: dict[str, object] = updates,
                ) -> None:
                    register_model_provider(context)
                    context._model_inference_downstream_requirements.append(
                        forged_requirement(**updates)
                    )

                loaded = load_contribution(register=register)
                assert_failed_provider_validation(loaded, expected_detail)

    def test_loading_rejects_staged_requirement_on_non_model_provider(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            context.provide_capability(
                provider_id=PROVIDER_ID,
                capability_name="browser.navigate",
                risk_class="high",
                handler=context_handler,
            )
            context._model_inference_downstream_requirements.append(forged_requirement())

        loaded = load_contribution(
            register=register,
            provides=(MODEL_INFER_CAPABILITY_NAME, "browser.navigate"),
        )

        assert_failed_provider_validation(loaded, "must provide model.infer")

    def test_loading_rejects_staged_missing_or_legacy_handler(self) -> None:
        handlers = (
            (None, "exactly one same-plugin model.infer handler"),
            (legacy_handler, "handler must accept context"),
        )
        for handler, expected_detail in handlers:
            with self.subTest(handler=handler):

                def register(
                    context: RuntimeRegistrationContext,
                    *,
                    handler=handler,
                ) -> None:
                    register_model_provider(context, handler=handler)
                    context._model_inference_downstream_requirements.append(forged_requirement())

                loaded = load_contribution(register=register)
                assert_failed_provider_validation(loaded, expected_detail)

    def test_loading_rejects_duplicate_staged_requirement(self) -> None:
        def register(context: RuntimeRegistrationContext) -> None:
            register_model_provider(context)
            requirement = forged_requirement()
            context._model_inference_downstream_requirements.extend((requirement, requirement))

        loaded = load_contribution(register=register)

        assert_failed_provider_validation(loaded, "already declared")


def registered_model_context(
    *,
    handler: Callable[..., object] | None = context_handler,
) -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    register_model_provider(context, handler=handler)
    return context


def register_model_provider(
    context: RuntimeRegistrationContext,
    *,
    provider_id: str = PROVIDER_ID,
    handler: Callable[..., object] | None = context_handler,
) -> None:
    context.provide_capability(
        provider_id=provider_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handler,
    )


def declare_composite_authority(context: RuntimeRegistrationContext) -> None:
    context.declare_model_inference_authority(
        provider_id=PROVIDER_ID,
        provider_class="composite_model",
        data_egress_class="delegated",
    )


def forged_requirement(
    **updates: object,
) -> ModelInferenceDownstreamProviderRequirementDescriptor:
    values: dict[str, object] = {
        "provider_id": PROVIDER_ID,
        "provider_plugin_id": PLUGIN_ID,
        "execution_profile": PROFILE,
        "role": MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "required": True,
    }
    values.update(updates)
    requirement = object.__new__(ModelInferenceDownstreamProviderRequirementDescriptor)
    for field_name, field_value in values.items():
        object.__setattr__(requirement, field_name, field_value)
    return requirement


def load_contribution(
    *,
    register: Callable[[RuntimeRegistrationContext], None],
    provides: tuple[str, ...] = (MODEL_INFER_CAPABILITY_NAME,),
    requires: tuple[str, ...] = (MODEL_INFER_CAPABILITY_NAME,),
    supply_missing_model_authorities: bool = True,
):
    activated = activated_manifest(provides=provides, requires=requires)

    def run_entrypoint(entrypoint, *, manifest_path, context):
        register(context)
        if supply_missing_model_authorities:
            authority_provider_ids = {
                authority.provider_id for authority in context.model_inference_authorities
            }
            for provider in context.provider_descriptors:
                if (
                    provider.capability_name == MODEL_INFER_CAPABILITY_NAME
                    and provider.provider_id not in authority_provider_ids
                ):
                    context.declare_model_inference_authority(
                        provider_id=provider.provider_id,
                        provider_class="local_runtime",
                        data_egress_class="local_process",
                    )

    with patch.object(runtime_loading, "run_runtime_entrypoint", side_effect=run_entrypoint):
        return runtime_loading.load_runtime_contribution(activated)


def activated_manifest(
    *,
    provides: tuple[str, ...],
    requires: tuple[str, ...],
) -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Composite fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:register"},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": "high"} for capability_name in provides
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
        manifest_digest="fixture-digest",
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


if __name__ == "__main__":
    unittest.main()
