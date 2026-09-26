from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerProviderRuntimeFacetValidationError,
    materialize_computer_provider_runtime_facets,
)
from branespace.app.services.extensions.runtime.facets.computer_registration import (
    ComputerArtifactAcquisitionDeclaration,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME as CAPABILITY,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST as DIGEST,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID as CONTRACT,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID as STEWARD,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)
from tests.integration.extensions.runtime_computer import (
    test_plugin_runtime_computer_facets as fixture,
)

_ACQUISITION_ID = fixture.PROVIDER_ID + ".snapshot"


def _common():
    return dict(
        providers=(
            fixture.computer_provider(),
            ActiveCapabilityProviderDescriptor(
                provider_id=_ACQUISITION_ID,
                provider_plugin_id=fixture.PLUGIN_ID,
                capability_name=CAPABILITY,
                risk_class=RiskClass.CRITICAL,
            ),
        ),
        handlers=(
            fixture.computer_handler_reference(),
            ProviderHandlerReference(
                provider_id=_ACQUISITION_ID,
                provider_plugin_id=fixture.PLUGIN_ID,
                capability_name=CAPABILITY,
                handler=fixture.execution_handler,
            ),
        ),
        resolvers=(fixture.computer_resolver_reference(),),
        sidecars=(
            fixture.computer_sidecar(),
            ProviderContractSidecarResult(
                provider_id=_ACQUISITION_ID,
                provider_plugin_id=fixture.PLUGIN_ID,
                capability_name=CAPABILITY,
                steward_plugin_id=STEWARD,
                contract_id=CONTRACT,
                contract_digest=DIGEST,
                activated_manifest_digest=fixture.MANIFEST_DIGEST,
                runtime_artifact_revision=fixture.ARTIFACT_REVISION,
            ),
        ),
        runtime_artifact_snapshot=fixture.computer_artifact_snapshot(),
        runtime_entrypoint="runtime:register",
        artifact_acquisitions=(
            ComputerArtifactAcquisitionDeclaration(fixture.PROVIDER_ID, _ACQUISITION_ID),
        ),
    )


class ComputerArtifactAcquisitionRegistrationTests(unittest.TestCase):
    def _materialize(self, **overrides):
        return materialize_computer_provider_runtime_facets(
            fixture.activated_computer_plugin(), **(_common() | overrides)
        )

    def test_optional_link_is_carried_as_exact_recipe_identity(self):
        (facet,) = self._materialize()
        self.assertEqual(facet.artifact_acquisition_provider_id, _ACQUISITION_ID)
        self.assertEqual(
            facet.supervisor_launch_recipe.artifact_acquisition_provider_id, _ACQUISITION_ID
        )
        self.assertEqual(facet.provider_id, fixture.PROVIDER_ID)

    def test_unlinked_or_ambiguous_acquisition_provider_is_rejected(self):
        for declarations in (
            (),
            (ComputerArtifactAcquisitionDeclaration("other.provider", _ACQUISITION_ID),),
            _common()["artifact_acquisitions"] * 2,
        ):
            with (
                self.subTest(declarations=declarations),
                self.assertRaises(ComputerProviderRuntimeFacetValidationError),
            ):
                self._materialize(artifact_acquisitions=declarations)

    def test_acquisition_cannot_borrow_other_plugin_or_release_identity(self):
        common = _common()
        for field, value in (
            ("provider_plugin_id", "other.plugin"),
            ("activated_manifest_digest", "sha256:" + "f" * 64),
            ("runtime_artifact_revision", "sha256:" + "f" * 64),
            ("contract_digest", "sha256:" + "f" * 64),
            ("capability_name", "computer.execute"),
        ):
            sidecar = replace(common["sidecars"][1], **{field: value})
            with (
                self.subTest(field=field),
                self.assertRaises(ComputerProviderRuntimeFacetValidationError),
            ):
                self._materialize(sidecars=(common["sidecars"][0], sidecar))

    def test_acquisition_requires_critical_provider_and_exact_handler(self):
        common = _common()
        for kwargs in (
            {
                "providers": (
                    common["providers"][0],
                    replace(common["providers"][1], risk_class=RiskClass.LOW),
                )
            },
            {"handlers": (common["handlers"][0],)},
            {
                "handlers": (
                    common["handlers"][0],
                    replace(common["handlers"][1], provider_plugin_id="other.plugin"),
                )
            },
        ):
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaises(ComputerProviderRuntimeFacetValidationError),
            ):
                self._materialize(**kwargs)

    def test_public_registration_requires_explicit_execute_parent(self):
        context = RuntimeRegistrationContext(plugin_id=fixture.PLUGIN_ID)
        declaration = dict(
            provider_id=fixture.PROVIDER_ID,
            acquisition_provider_id=_ACQUISITION_ID,
            steward_plugin_id=STEWARD,
            contract_id=CONTRACT,
            contract_digest=DIGEST,
            handler=fixture.execution_handler,
        )
        with self.assertRaises(CapabilityRegistrationError):
            context.declare_computer_artifact_acquisition(**declaration)
        context.provide_capability(
            provider_id=fixture.PROVIDER_ID,
            capability_name="computer.execute",
            risk_class=RiskClass.CRITICAL,
            handler=fixture.execution_handler,
        )
        context.declare_computer_artifact_acquisition(**declaration)
        self.assertEqual(
            context.computer_artifact_acquisitions,
            (ComputerArtifactAcquisitionDeclaration(fixture.PROVIDER_ID, _ACQUISITION_ID),),
        )
        with self.assertRaises(CapabilityRegistrationError):
            context.declare_computer_artifact_acquisition(**declaration)
