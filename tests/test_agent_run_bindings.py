from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, replace

from branespace.app.services.agent_runs.bindings import (
    AgentRunBindingError,
    PreparedAgentRunBinding,
    prepare_agent_run_binding,
    prepared_agent_run_binding_matches,
    rederive_prepared_agent_run_binding,
    revalidate_prepared_agent_run_binding,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderHandlerReference,
)
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    PROVIDER_CLASS_CLOUD_API,
    PROVIDER_CLASS_COMPOSITE_MODEL,
)
from branespace.kernel.domain.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

CALLER_PLUGIN_ID = "ai.example.caller"
AGENT_PLUGIN_ID = "ai.example.agent"
AGENT_PROVIDER_ID = "ai.example.agent.default"
MODEL_PLUGIN_ID = "ai.example.model"
MODEL_PROVIDER_ID = "ai.example.model.default"
MODEL_ID = "example-model-1"

SECOND_AGENT_PLUGIN_ID = "ai.example.agent.second"
SECOND_AGENT_PROVIDER_ID = "ai.example.agent.second.default"
SECOND_MODEL_PLUGIN_ID = "ai.example.model.second"
SECOND_MODEL_PROVIDER_ID = "ai.example.model.second.default"

AGENT_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
MODEL_MANIFEST_DIGEST = "sha256:" + ("2" * 64)
SECOND_AGENT_MANIFEST_DIGEST = "sha256:" + ("3" * 64)
SECOND_MODEL_MANIFEST_DIGEST = "sha256:" + ("4" * 64)

RUNTIME_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)
MODEL_AUTHORITY_SCOPE_DIGEST = (
    "sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940"
)
BINDING_DIGEST = "sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b"
AGENT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:55ffdfe59e73aed0d97e2d49a37ee0fb6fb8147050df6f2c04df3100b9d1db70"
)


def agent_handler(request, context):
    raise AssertionError("agent handler must not be invoked while binding")


def model_handler(request):
    raise AssertionError("model handler must not be invoked while binding")


def legacy_agent_handler(request):
    raise AssertionError("agent handler must not be invoked while binding")


class AgentRunBindingGoldenTests(unittest.TestCase):
    def test_prepares_exact_golden_binding_and_authority(self) -> None:
        prepared = prepared_binding()

        self.assertIsInstance(prepared, PreparedAgentRunBinding)
        self.assertEqual(prepared.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(prepared.agent_provider_id, AGENT_PROVIDER_ID)
        self.assertEqual(prepared.model_provider_id, MODEL_PROVIDER_ID)
        self.assertEqual(prepared.selected_model_id, MODEL_ID)
        self.assertEqual(prepared.execution_profile, AGENT_RUN_EXECUTION_PROFILE)
        self.assertEqual(prepared.runtime_requirement.digest, RUNTIME_REQUIREMENT_DIGEST)
        self.assertEqual(prepared.model_authority_scope.digest, MODEL_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(prepared.binding.digest, BINDING_DIGEST)
        self.assertEqual(prepared.authority_scope.digest, AGENT_AUTHORITY_SCOPE_DIGEST)
        self.assertEqual(
            prepared.binding.payload,
            {
                "schema_id": "agent.run.binding.v1",
                "schema_version": 1,
                "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
                "agent_provider": {
                    "role": "agent.run.agent_provider",
                    "provider_id": AGENT_PROVIDER_ID,
                    "provider_plugin_id": AGENT_PLUGIN_ID,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "risk_class": "high",
                    "activated_manifest_digest": AGENT_MANIFEST_DIGEST,
                },
                "model_provider": {
                    "role": "agent.run.model_provider",
                    "provider_id": MODEL_PROVIDER_ID,
                    "provider_plugin_id": MODEL_PLUGIN_ID,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "activated_manifest_digest": MODEL_MANIFEST_DIGEST,
                    "provider_class": PROVIDER_CLASS_CLOUD_API,
                    "data_egress_class": DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
                    "connection_type_id": None,
                },
                "selected_model_id": MODEL_ID,
                "model_authority_scope_digest": MODEL_AUTHORITY_SCOPE_DIGEST,
                "runtime_requirement_digest": RUNTIME_REQUIREMENT_DIGEST,
            },
        )
        self.assertEqual(
            prepared.authority_scope.payload,
            {
                "schema_version": 1,
                "agent_provider": {
                    "provider_id": AGENT_PROVIDER_ID,
                    "provider_plugin_id": AGENT_PLUGIN_ID,
                    "provider_class": "in_process_strategy",
                    "direct_egress_class": "none",
                },
                "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
                "model_authority_scope": prepared.model_authority_scope.payload,
                "binding_digest": BINDING_DIGEST,
            },
        )
        with self.assertRaises(FrozenInstanceError):
            prepared.caller_plugin_id = "changed"

    def test_all_route_values_are_explicit_and_extra_providers_do_not_supply_defaults(
        self,
    ) -> None:
        snapshot = runtime_snapshot(additional_routes=True)
        prepared = prepare_agent_run_binding(
            runtime_snapshot=snapshot,
            caller_plugin_id=CALLER_PLUGIN_ID,
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
        )

        self.assertEqual(prepared.agent_provider_id, AGENT_PROVIDER_ID)
        self.assertEqual(prepared.model_provider_id, MODEL_PROVIDER_ID)
        for field_name in ("agent_provider_id", "model_provider_id", "model_id"):
            arguments = {
                "runtime_snapshot": snapshot,
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "agent_provider_id": AGENT_PROVIDER_ID,
                "model_provider_id": MODEL_PROVIDER_ID,
                "model_id": MODEL_ID,
            }
            arguments[field_name] = None
            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(AgentRunBindingError, "selected explicitly"),
            ):
                prepare_agent_run_binding(**arguments)

    def test_caller_must_be_active_and_require_only_agent_run(self) -> None:
        prepared = prepared_binding()
        self.assertNotIn(
            MODEL_INFER_CAPABILITY_NAME,
            runtime_snapshot().active_capabilities.required_by_plugin(CALLER_PLUGIN_ID),
        )
        self.assertEqual(prepared.caller_plugin_id, CALLER_PLUGIN_ID)

        cases = (
            (runtime_snapshot(caller_active=False), "caller plugin is not active"),
            (runtime_snapshot(caller_requires_agent=False), "does not require agent.run"),
        )
        for snapshot, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(AgentRunBindingError, reason):
                prepare_agent_run_binding(
                    runtime_snapshot=snapshot,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                )

    def test_runtime_uncertainty_and_caller_failure_block_binding(self) -> None:
        base = runtime_snapshot()
        cases = (
            (replace(base, source_error_count=1), "source state is uncertain"),
            (replace(base, source_conflict_count=1), "source state is uncertain"),
            (replace(base, lifecycle_error="private lifecycle detail"), "lifecycle state"),
            (replace(base, activation_error="private activation detail"), "activation state"),
            (
                replace(
                    base,
                    plugin_results=(
                        PluginRuntimeLoadResult(
                            plugin_id=CALLER_PLUGIN_ID,
                            state=PluginRuntimeLoadState.FAILED_IMPORT,
                            detail="private import detail",
                        ),
                    ),
                ),
                "caller plugin runtime contribution failed",
            ),
        )

        for snapshot, reason in cases:
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(
                    AgentRunBindingError,
                    reason,
                ),
            ):
                prepare_agent_run_binding(
                    runtime_snapshot=snapshot,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                )

    def test_unrelated_runtime_failure_does_not_block_exact_binding(self) -> None:
        snapshot = replace(
            runtime_snapshot(),
            plugin_results=(
                PluginRuntimeLoadResult(
                    plugin_id="ai.example.unrelated",
                    state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                    detail="private unrelated detail",
                ),
            ),
        )

        prepared = prepare_agent_run_binding(
            runtime_snapshot=snapshot,
            caller_plugin_id=CALLER_PLUGIN_ID,
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
        )

        self.assertEqual(prepared.agent_provider_id, AGENT_PROVIDER_ID)
        self.assertEqual(prepared.model_provider_id, MODEL_PROVIDER_ID)


class AgentRunBindingRejectionTests(unittest.TestCase):
    def test_missing_ambiguous_and_stale_selected_artifacts_fail_closed(self) -> None:
        base = runtime_snapshot()
        agent_ref = provider_handler_reference(AGENT_PROVIDER_ID, AGENT_PLUGIN_ID, agent_handler)
        model_ref = provider_handler_reference(MODEL_PROVIDER_ID, MODEL_PLUGIN_ID, model_handler)
        requirement = AgentRunModelRequirementDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=AGENT_PLUGIN_ID,
        )
        authority = model_authority_descriptor()
        manifests = base.activated_manifest_digests
        malformed_manifest = object.__new__(ActivatedPluginManifestDigest)
        object.__setattr__(malformed_manifest, "plugin_id", AGENT_PLUGIN_ID)
        object.__setattr__(malformed_manifest, "manifest_digest", "not-a-digest")
        object.__setattr__(malformed_manifest, "runtime_artifact_revision", None)

        cases = (
            (replace(base, provider_handlers=(model_ref,)), "agent provider must have exactly one"),
            (
                replace(base, provider_handlers=(agent_ref, agent_ref, model_ref)),
                "agent provider must have exactly one",
            ),
            (
                replace(
                    base,
                    provider_handlers=(
                        provider_handler_reference(
                            AGENT_PROVIDER_ID,
                            "ai.example.stale",
                            agent_handler,
                        ),
                        model_ref,
                    ),
                ),
                "agent provider handler does not match",
            ),
            (replace(base, agent_run_model_requirements=()), "runtime requirement"),
            (
                replace(base, agent_run_model_requirements=(requirement, requirement)),
                "runtime requirement",
            ),
            (
                replace(
                    base,
                    agent_run_model_requirements=(
                        AgentRunModelRequirementDescriptor(
                            provider_id=AGENT_PROVIDER_ID,
                            provider_plugin_id="ai.example.stale",
                        ),
                    ),
                ),
                "runtime requirement is stale",
            ),
            (replace(base, provider_handlers=(agent_ref,)), "model provider must have exactly one"),
            (
                replace(base, provider_handlers=(agent_ref, model_ref, model_ref)),
                "model provider must have exactly one",
            ),
            (
                replace(
                    base,
                    provider_handlers=(
                        agent_ref,
                        provider_handler_reference(
                            MODEL_PROVIDER_ID,
                            "ai.example.stale",
                            model_handler,
                        ),
                    ),
                ),
                "model provider handler does not match",
            ),
            (replace(base, model_inference_authorities=()), "model inference authority"),
            (
                replace(base, model_inference_authorities=(authority, authority)),
                "model inference authority",
            ),
            (
                replace(
                    base,
                    model_inference_authorities=(
                        model_authority_descriptor(plugin_id="ai.example.stale"),
                    ),
                ),
                "authority does not match",
            ),
            (
                replace(
                    base,
                    activated_manifest_digests=tuple(
                        manifest for manifest in manifests if manifest.plugin_id != AGENT_PLUGIN_ID
                    ),
                ),
                "activated manifest digest",
            ),
            (
                replace(
                    base,
                    activated_manifest_digests=(manifests[0], manifests[0], manifests[1]),
                ),
                "activated manifest digest",
            ),
            (
                replace(
                    base,
                    activated_manifest_digests=(
                        malformed_manifest,
                        manifests[1],
                    ),
                ),
                "canonical sha256 digest",
            ),
        )
        for snapshot, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(AgentRunBindingError, reason):
                prepare_from_snapshot(snapshot)

    def test_missing_or_ambiguous_provider_identity_fails_closed(self) -> None:
        with self.assertRaisesRegex(AgentRunBindingError, "agent provider is not active"):
            prepare_from_snapshot(runtime_snapshot(), agent_provider_id="ai.example.missing")
        with self.assertRaisesRegex(AgentRunBindingError, "model provider is not active"):
            prepare_from_snapshot(runtime_snapshot(), model_provider_id="ai.example.missing")

        snapshot = runtime_snapshot()
        snapshot.active_capabilities._descriptors_by_capability[AGENT_RUN_CAPABILITY_NAME].add(
            ActiveCapabilityProviderDescriptor(
                provider_id=AGENT_PROVIDER_ID,
                provider_plugin_id="ai.example.duplicate",
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class="high",
            )
        )
        with self.assertRaisesRegex(AgentRunBindingError, "binding is ambiguous"):
            prepare_from_snapshot(snapshot)

    def test_low_risk_dependency_handler_same_plugin_and_terminal_rules(self) -> None:
        low_risk_cases = (
            (runtime_snapshot(agent_risk="medium"), "agent provider risk class must be high"),
            (runtime_snapshot(model_risk="medium"), "model provider risk class must be high"),
            (
                runtime_snapshot(agent_requires_model=False),
                "agent provider plugin does not require model.infer",
            ),
        )
        for snapshot, reason in low_risk_cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(AgentRunBindingError, reason):
                prepare_from_snapshot(snapshot)

        legacy = runtime_snapshot()
        legacy = replace(
            legacy,
            provider_handlers=(
                provider_handler_reference(
                    AGENT_PROVIDER_ID,
                    AGENT_PLUGIN_ID,
                    legacy_agent_handler,
                ),
                legacy.provider_handlers[1],
            ),
        )
        with self.assertRaisesRegex(AgentRunBindingError, "handler must accept context"):
            prepare_from_snapshot(legacy)

        same_plugin = runtime_snapshot(model_plugin_id=AGENT_PLUGIN_ID)
        with self.assertRaisesRegex(AgentRunBindingError, "different plugins"):
            prepare_from_snapshot(same_plugin)

        composite = runtime_snapshot(
            model_provider_class=PROVIDER_CLASS_COMPOSITE_MODEL,
            model_data_egress_class=DATA_EGRESS_CLASS_DELEGATED,
        )
        with self.assertRaisesRegex(AgentRunBindingError, "must be terminal"):
            prepare_from_snapshot(composite)

        downstream = replace(
            runtime_snapshot(),
            model_inference_downstream_requirements=(
                ModelInferenceDownstreamProviderRequirementDescriptor(
                    provider_id=MODEL_PROVIDER_ID,
                    provider_plugin_id=MODEL_PLUGIN_ID,
                    execution_profile=MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
                ),
            ),
        )
        with self.assertRaisesRegex(AgentRunBindingError, "must not require a downstream model"):
            prepare_from_snapshot(downstream)


class AgentRunBindingRevalidationTests(unittest.TestCase):
    def test_unrelated_providers_do_not_change_binding_and_cannot_replace_selection(
        self,
    ) -> None:
        prepared = prepared_binding()
        expanded = runtime_snapshot(additional_routes=True)

        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=expanded,
            prepared=prepared,
        )

        self.assertEqual(current.model_provider_id, MODEL_PROVIDER_ID)
        self.assertNotEqual(current.model_provider_id, SECOND_MODEL_PROVIDER_ID)

        remaining_descriptors = tuple(
            descriptor
            for capability_name in (AGENT_RUN_CAPABILITY_NAME, MODEL_INFER_CAPABILITY_NAME)
            for descriptor in expanded.active_capabilities.descriptors_for(capability_name)
            if descriptor.provider_id != MODEL_PROVIDER_ID
        )
        without_selected = replace(
            expanded,
            active_capabilities=ActiveCapabilityRegistry.from_descriptors(
                active_plugins=(
                    ActivePluginDescriptor(
                        plugin_id=CALLER_PLUGIN_ID,
                        required_capabilities=(AGENT_RUN_CAPABILITY_NAME,),
                    ),
                    ActivePluginDescriptor(
                        plugin_id=AGENT_PLUGIN_ID,
                        required_capabilities=(MODEL_INFER_CAPABILITY_NAME,),
                    ),
                    ActivePluginDescriptor(plugin_id=MODEL_PLUGIN_ID),
                    ActivePluginDescriptor(
                        plugin_id=SECOND_AGENT_PLUGIN_ID,
                        required_capabilities=(MODEL_INFER_CAPABILITY_NAME,),
                    ),
                    ActivePluginDescriptor(plugin_id=SECOND_MODEL_PLUGIN_ID),
                ),
                providers=remaining_descriptors,
            ),
        )

        self.assertFalse(
            prepared_agent_run_binding_matches(
                runtime_snapshot=without_selected,
                prepared=prepared,
            )
        )
        with self.assertRaisesRegex(AgentRunBindingError, "model provider is not active"):
            revalidate_prepared_agent_run_binding(
                runtime_snapshot=without_selected,
                prepared=prepared,
            )

    def test_rederivation_matches_new_handler_objects_but_rejects_manifest_drift(self) -> None:
        prepared = prepared_binding()

        def current_agent_handler(request, context):
            return "current-agent-handler"

        def current_model_handler(request):
            return "current-model-handler"

        rematerialized = runtime_snapshot()
        rematerialized = replace(
            rematerialized,
            provider_handlers=(
                provider_handler_reference(
                    AGENT_PROVIDER_ID,
                    AGENT_PLUGIN_ID,
                    current_agent_handler,
                ),
                provider_handler_reference(
                    MODEL_PROVIDER_ID,
                    MODEL_PLUGIN_ID,
                    current_model_handler,
                ),
            ),
        )
        self.assertTrue(
            prepared_agent_run_binding_matches(
                runtime_snapshot=rematerialized,
                prepared=prepared,
            )
        )
        current = revalidate_prepared_agent_run_binding(
            runtime_snapshot=rematerialized,
            prepared=prepared,
        )
        self.assertIs(current.agent_handler.handler, current_agent_handler)
        self.assertIs(current.model_handler.handler, current_model_handler)
        self.assertEqual(current.agent_handler.handler(None, None), "current-agent-handler")
        self.assertEqual(current.model_handler.handler(None), "current-model-handler")

        drifted = runtime_snapshot(agent_manifest_digest="sha256:" + ("9" * 64))
        rederived = rederive_prepared_agent_run_binding(
            runtime_snapshot=drifted,
            prepared=prepared,
        )
        self.assertNotEqual(rederived.binding.digest, prepared.binding.digest)
        self.assertFalse(
            prepared_agent_run_binding_matches(runtime_snapshot=drifted, prepared=prepared)
        )
        with self.assertRaisesRegex(AgentRunBindingError, "changed during revalidation"):
            revalidate_prepared_agent_run_binding(
                runtime_snapshot=drifted,
                prepared=prepared,
            )


def prepared_binding() -> PreparedAgentRunBinding:
    return prepare_from_snapshot(runtime_snapshot())


def prepare_from_snapshot(
    snapshot: PluginRuntimeLoadingResult,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    model_provider_id: str = MODEL_PROVIDER_ID,
) -> PreparedAgentRunBinding:
    return prepare_agent_run_binding(
        runtime_snapshot=snapshot,
        caller_plugin_id=CALLER_PLUGIN_ID,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=MODEL_ID,
    )


def runtime_snapshot(
    *,
    caller_active: bool = True,
    caller_requires_agent: bool = True,
    agent_plugin_id: str = AGENT_PLUGIN_ID,
    model_plugin_id: str = MODEL_PLUGIN_ID,
    agent_risk: str = "high",
    model_risk: str = "high",
    agent_requires_model: bool = True,
    model_provider_class: str = PROVIDER_CLASS_CLOUD_API,
    model_data_egress_class: str = DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    agent_manifest_digest: str = AGENT_MANIFEST_DIGEST,
    additional_routes: bool = False,
) -> PluginRuntimeLoadingResult:
    requirements_by_plugin: dict[str, set[str]] = {}
    if caller_active:
        requirements_by_plugin[CALLER_PLUGIN_ID] = (
            {AGENT_RUN_CAPABILITY_NAME} if caller_requires_agent else set()
        )
    requirements_by_plugin.setdefault(agent_plugin_id, set())
    if agent_requires_model:
        requirements_by_plugin[agent_plugin_id].add(MODEL_INFER_CAPABILITY_NAME)
    requirements_by_plugin.setdefault(model_plugin_id, set())

    providers = [
        ActiveCapabilityProviderDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=agent_plugin_id,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            risk_class=agent_risk,
        ),
        ActiveCapabilityProviderDescriptor(
            provider_id=MODEL_PROVIDER_ID,
            provider_plugin_id=model_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=model_risk,
        ),
    ]
    handlers = [
        provider_handler_reference(AGENT_PROVIDER_ID, agent_plugin_id, agent_handler),
        provider_handler_reference(MODEL_PROVIDER_ID, model_plugin_id, model_handler),
    ]
    agent_requirements = [
        AgentRunModelRequirementDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=agent_plugin_id,
        )
    ]
    model_authorities = [
        model_authority_descriptor(
            plugin_id=model_plugin_id,
            provider_class=model_provider_class,
            data_egress_class=model_data_egress_class,
        )
    ]
    manifest_digests = {
        agent_plugin_id: agent_manifest_digest,
        model_plugin_id: MODEL_MANIFEST_DIGEST,
    }

    if additional_routes:
        requirements_by_plugin[SECOND_AGENT_PLUGIN_ID] = {MODEL_INFER_CAPABILITY_NAME}
        requirements_by_plugin[SECOND_MODEL_PLUGIN_ID] = set()
        providers.extend(
            (
                ActiveCapabilityProviderDescriptor(
                    provider_id=SECOND_AGENT_PROVIDER_ID,
                    provider_plugin_id=SECOND_AGENT_PLUGIN_ID,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    risk_class="high",
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id=SECOND_MODEL_PROVIDER_ID,
                    provider_plugin_id=SECOND_MODEL_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    risk_class="high",
                ),
            )
        )
        handlers.extend(
            (
                provider_handler_reference(
                    SECOND_AGENT_PROVIDER_ID,
                    SECOND_AGENT_PLUGIN_ID,
                    agent_handler,
                ),
                provider_handler_reference(
                    SECOND_MODEL_PROVIDER_ID,
                    SECOND_MODEL_PLUGIN_ID,
                    model_handler,
                ),
            )
        )
        agent_requirements.append(
            AgentRunModelRequirementDescriptor(
                provider_id=SECOND_AGENT_PROVIDER_ID,
                provider_plugin_id=SECOND_AGENT_PLUGIN_ID,
            )
        )
        model_authorities.append(
            model_authority_descriptor(
                provider_id=SECOND_MODEL_PROVIDER_ID,
                plugin_id=SECOND_MODEL_PLUGIN_ID,
            )
        )
        manifest_digests[SECOND_AGENT_PLUGIN_ID] = SECOND_AGENT_MANIFEST_DIGEST
        manifest_digests[SECOND_MODEL_PLUGIN_ID] = SECOND_MODEL_MANIFEST_DIGEST

    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(
                plugin_id=plugin_id,
                required_capabilities=tuple(sorted(requirements)),
            )
            for plugin_id, requirements in sorted(requirements_by_plugin.items())
        ),
        providers=providers,
    )
    return PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(plugin_id=plugin_id, manifest_digest=digest)
            for plugin_id, digest in manifest_digests.items()
        ),
        provider_handlers=tuple(handlers),
        model_inference_authorities=tuple(model_authorities),
        agent_run_model_requirements=tuple(agent_requirements),
    )


def provider_handler_reference(
    provider_id: str,
    plugin_id: str,
    handler,
) -> ProviderHandlerReference:
    capability_name = (
        AGENT_RUN_CAPABILITY_NAME
        if provider_id in (AGENT_PROVIDER_ID, SECOND_AGENT_PROVIDER_ID)
        else MODEL_INFER_CAPABILITY_NAME
    )
    return ProviderHandlerReference(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        capability_name=capability_name,
        handler=handler,
    )


def model_authority_descriptor(
    *,
    provider_id: str = MODEL_PROVIDER_ID,
    plugin_id: str = MODEL_PLUGIN_ID,
    provider_class: str = PROVIDER_CLASS_CLOUD_API,
    data_egress_class: str = DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
) -> ModelInferenceProviderAuthorityDescriptor:
    return ModelInferenceProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=plugin_id,
        provider_class=provider_class,
        data_egress_class=data_egress_class,
        connection_type_id=None,
    )


if __name__ == "__main__":
    unittest.main()
