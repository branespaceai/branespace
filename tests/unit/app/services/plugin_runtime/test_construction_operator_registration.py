from __future__ import annotations

import unittest

from branespace.app.services.extensions.runtime.loading.commands import (
    retained_handler_with_runtime_import_scope,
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
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractSidecarValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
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

        self.assertEqual(context.provider_contract_claims, (claim,))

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


if __name__ == "__main__":
    unittest.main()
