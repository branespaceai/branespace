from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from functools import wraps
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.services.extensions.runtime.loading.commands import (
    retained_handler_with_runtime_import_scope,
)
from branespace.app.services.extensions.runtime.loading.contribution_materialization import (
    _runtime_artifact_snapshot_validation_error,
)
from branespace.app.services.extensions.runtime.loading.contribution_publication import (
    RuntimeContribution,
    publish_runtime_contributions,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.provider_registration_views import (
    rematerialize_provider_handler_reference,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactFile
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractSidecarValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

_PLUGIN_ID = "ai.example.construction_records"
_PROVIDER_ID = "ai.example.construction_records.transform"
_STEWARD_PLUGIN_ID = "ai.example.record_contracts"
_CONTRACT_ID = "construction.transform.record.v1"
_DIGEST = "sha256:" + "1" * 64


def transform(payload):
    return payload


class ConstructionOperatorRegistrationTests(unittest.TestCase):
    def test_typed_registration_atomically_creates_existing_contribution_types(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=_PLUGIN_ID)

        context.provide_construction_operator(
            provider_id=_PROVIDER_ID,
            steward_plugin_id=_STEWARD_PLUGIN_ID,
            contract_id=_CONTRACT_ID,
            contract_digest=_DIGEST,
            handler=transform,
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        self.assertEqual(len(context.provider_handlers), 1)
        self.assertEqual(len(context.provider_contract_claims), 1)
        descriptor = context.provider_descriptors[0]
        self.assertEqual(descriptor.provider_id, _PROVIDER_ID)
        self.assertEqual(
            descriptor.capability_name,
            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertIs(descriptor.risk_class, RiskClass.HIGH)
        self.assertIs(context.provider_handlers[0].handler, transform)
        self.assertFalse(context.provider_handlers[0].accepts_context)
        claim = context.provider_contract_claims[0]
        self.assertEqual(claim.provider_id, _PROVIDER_ID)
        self.assertEqual(claim.steward_plugin_id, _STEWARD_PLUGIN_ID)
        self.assertEqual(claim.contract_id, _CONTRACT_ID)
        self.assertEqual(claim.contract_digest, _DIGEST)

    def test_generic_registration_rejects_only_the_exact_reserved_capability(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=_PLUGIN_ID)

        with self.assertRaisesRegex(
            CapabilityRegistrationError,
            "provide_construction_operator",
        ):
            context.provide_capability(
                provider_id=_PROVIDER_ID,
                capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                handler=transform,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())
        self.assertEqual(context.provider_contract_claims, ())

        context.provide_capability(
            provider_id="ai.example.construction_records.neighbor",
            capability_name="construction.transformer",
            risk_class=RiskClass.HIGH,
            handler=transform,
        )
        self.assertEqual(len(context.provider_descriptors), 1)

    def test_handler_and_claim_failures_leave_all_registration_lanes_empty(self) -> None:
        def no_arguments():
            return {}

        invalid_cases = (
            ("no arguments", no_arguments, _DIGEST),
            ("invalid claim", transform, "sha256:not-a-digest"),
        )
        for label, handler, digest in invalid_cases:
            with self.subTest(label=label):
                context = RuntimeRegistrationContext(plugin_id=_PLUGIN_ID)
                with self.assertRaises((CapabilityRegistrationError, ValueError)):
                    context.provide_construction_operator(
                        provider_id=_PROVIDER_ID,
                        steward_plugin_id=_STEWARD_PLUGIN_ID,
                        contract_id=_CONTRACT_ID,
                        contract_digest=digest,
                        handler=handler,
                    )
                self.assertEqual(context.provider_descriptors, ())
                self.assertEqual(context.provider_handlers, ())
                self.assertEqual(context.provider_contract_claims, ())

    def test_typed_registration_rejects_non_exact_or_non_sync_handlers_atomically(self) -> None:
        def two_arguments(payload, context):
            return payload, context

        def default_argument(payload=None):
            return payload

        def variable_arguments(*payloads):
            return payloads

        def variable_keywords(payload, **context):
            return payload, context

        def keyword_only(*, payload):
            return payload

        def generator(payload):
            yield payload

        async def coroutine(payload):
            return payload

        async def async_generator(payload):
            yield payload

        class CallableObject:
            def __call__(self, payload):
                return payload

        @wraps(transform)
        def decorated(*args, **kwargs):
            return transform(*args, **kwargs)

        handlers = (
            two_arguments,
            default_argument,
            variable_arguments,
            variable_keywords,
            keyword_only,
            generator,
            coroutine,
            async_generator,
            CallableObject(),
            decorated,
        )
        for handler in handlers:
            with self.subTest(handler=handler):
                context = RuntimeRegistrationContext(plugin_id=_PLUGIN_ID)
                with self.assertRaises(CapabilityRegistrationError):
                    context.provide_construction_operator(
                        provider_id=_PROVIDER_ID,
                        steward_plugin_id=_STEWARD_PLUGIN_ID,
                        contract_id=_CONTRACT_ID,
                        contract_digest=_DIGEST,
                        handler=handler,
                    )
                self.assertEqual(context.provider_descriptors, ())
                self.assertEqual(context.provider_handlers, ())
                self.assertEqual(context.provider_contract_claims, ())

    def test_separate_contract_declaration_is_rejected_for_construction_provider(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=_PLUGIN_ID)
        context.provide_construction_operator(
            provider_id=_PROVIDER_ID,
            steward_plugin_id=_STEWARD_PLUGIN_ID,
            contract_id=_CONTRACT_ID,
            contract_digest=_DIGEST,
            handler=transform,
        )

        with self.assertRaisesRegex(
            ProviderContractSidecarValidationError,
            "registered atomically",
        ):
            context.declare_provider_contract(
                provider_id=_PROVIDER_ID,
                steward_plugin_id=_STEWARD_PLUGIN_ID,
                contract_id="construction.transform.second.v1",
                contract_digest="sha256:" + "2" * 64,
            )

        self.assertEqual(len(context.provider_contract_claims), 1)

    def test_publication_accepts_one_retained_handler_and_one_matching_sidecar(self) -> None:
        retained = retained_handler_with_runtime_import_scope(
            transform,
            module_name=__name__,
            manifest_path="/fixture/plugin.json",
            runtime_artifact_snapshot=None,
        )
        contribution = _contribution(handler=retained, sidecars=(_sidecar(),))

        results, registry, handlers, *_ = publish_runtime_contributions(
            plugin_results=[contribution.plugin_result],
            active_plugins=(contribution.active_plugin,),
            contributions=[contribution],
        )

        self.assertIs(results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            registry.providers_for(CONSTRUCTION_TRANSFORM_CAPABILITY_NAME),
            (_PROVIDER_ID,),
        )
        self.assertEqual(len(handlers), 1)

    def test_publication_rejects_missing_or_multiple_matching_sidecars_atomically(self) -> None:
        cases = (
            (),
            (
                _sidecar(),
                _sidecar(
                    contract_id="construction.transform.second.v1",
                    contract_digest="sha256:" + "2" * 64,
                ),
            ),
        )
        for sidecars in cases:
            with self.subTest(sidecar_count=len(sidecars)):
                contribution = _contribution(handler=transform, sidecars=sidecars)
                results, registry, handlers, *_ = publish_runtime_contributions(
                    plugin_results=[contribution.plugin_result],
                    active_plugins=(contribution.active_plugin,),
                    contributions=[contribution],
                )
                self.assertIs(
                    results[0].state,
                    PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                )
                self.assertEqual(
                    registry.providers_for(CONSTRUCTION_TRANSFORM_CAPABILITY_NAME),
                    (),
                )
                self.assertEqual(handlers, ())

    def test_plugin_supplied_private_artifact_association_is_dropped(self) -> None:
        canary = object()
        declared = ProviderHandlerReference(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            handler=transform,
            _runtime_artifact_snapshot=canary,
        )

        rematerialized = rematerialize_provider_handler_reference(declared)

        self.assertIs(declared._runtime_artifact_snapshot, canary)
        self.assertIsNone(rematerialized._runtime_artifact_snapshot)

    def test_materialization_accepts_only_the_exact_activated_artifact_snapshot(self) -> None:
        activated, snapshot = _activated_artifact_fixture()

        self.assertIsNone(
            _runtime_artifact_snapshot_validation_error(
                activated,
                runtime_artifact_snapshot=snapshot,
            )
        )
        for label, candidate in (
            ("wrong type", object()),
            ("wrong plugin", replace(snapshot, plugin_id="ai.example.other")),
            (
                "wrong revision",
                replace(snapshot, runtime_artifact_revision="sha256:" + "9" * 64),
            ),
        ):
            with self.subTest(label=label):
                self.assertIsNotNone(
                    _runtime_artifact_snapshot_validation_error(
                        activated,
                        runtime_artifact_snapshot=candidate,  # type: ignore[arg-type]
                    )
                )


def _contribution(
    *,
    handler,
    sidecars: tuple[ProviderContractSidecarResult, ...],
) -> RuntimeContribution:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )
    handler_reference = ProviderHandlerReference(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        handler=handler,
    )
    plugin_result = PluginRuntimeLoadResult(
        plugin_id=_PLUGIN_ID,
        state=PluginRuntimeLoadState.LOADED,
        detail="runtime loaded",
        provider_ids=(_PROVIDER_ID,),
        provider_handler_ids=(_PROVIDER_ID,),
        provider_contract_sidecars=sidecars,
    )
    return RuntimeContribution(
        plugin_result=plugin_result,
        active_plugin=ActivePluginDescriptor(_PLUGIN_ID),
        provider_descriptors=(provider,),
        provider_handlers=(handler_reference,),
        provider_contract_sidecars=sidecars,
        model_inference_authorities=(),
        model_inference_downstream_requirements=(),
        app_lifecycle_hook_descriptors=(),
        app_lifecycle_hook_handlers=(),
    )


def _sidecar(
    *,
    contract_id: str = _CONTRACT_ID,
    contract_digest: str = _DIGEST,
) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        activated_manifest_digest="sha256:" + "3" * 64,
        runtime_artifact_revision="sha256:" + "4" * 64,
        steward_plugin_id=_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )


def _activated_artifact_fixture() -> tuple[
    ActivatedPluginManifest,
    PluginRuntimeArtifactSnapshot,
]:
    content = b"def register(context):\n    return None\n"
    content_digest = "sha256:" + hashlib.sha256(content).hexdigest()
    revision = "sha256:" + "8" * 64
    artifact = RuntimeArtifactFile(
        path="provider.py",
        executable=False,
        size_bytes=len(content),
        content_digest=content_digest,
    )
    manifest = PluginManifest.from_mapping(
        {
            "id": _PLUGIN_ID,
            "name": "Construction records",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "provider:register"},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "runtime_artifacts": [artifact.path],
        }
    )
    activated = ActivatedPluginManifest(
        plugin_id=_PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest="sha256:" + "7" * 64,
        manifest=manifest,
        runtime_artifact_revision=revision,
    )
    snapshot = PluginRuntimeArtifactSnapshot(
        plugin_id=_PLUGIN_ID,
        runtime_artifact_revision=revision,
        root_path=Path("/fixture/runtime"),
        artifacts=(artifact,),
        contents=((artifact.path, content),),
    )
    return activated, snapshot


if __name__ == "__main__":
    unittest.main()
