from __future__ import annotations

import unittest
from dataclasses import fields
from types import SimpleNamespace

from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
    typed_domain_record_external_authorities_from_context,
    validate_domain_record_external_authority_runtime_contract,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError

PLUGIN_ID = "example.records"
PROVIDER_ID = "example.records.remote"
CONNECTION_TYPE_ID = "example.database"


def context_handler(request: object, context: object) -> object:
    return request, context


def contextless_handler(request: object) -> object:
    return request


class DomainRecordExternalAuthorityRuntimeFacetTests(unittest.TestCase):
    def test_descriptor_is_data_only_and_fixes_user_owned_remote_egress(self) -> None:
        descriptor = _descriptor()

        self.assertEqual(
            {field.name for field in fields(descriptor)},
            {
                "mode_id",
                "provider_id",
                "provider_plugin_id",
                "data_egress_class",
                "connection_type_id",
            },
        )
        self.assertEqual(descriptor.data_egress_class, "user_owned_remote")
        with self.assertRaises(ValueError):
            DomainRecordExternalAuthorityDescriptor(
                mode_id="remote",
                provider_id=PROVIDER_ID,
                provider_plugin_id=PLUGIN_ID,
                data_egress_class="local_process",
                connection_type_id=CONNECTION_TYPE_ID,
            )

    def test_registration_accepts_one_exact_context_provider(self) -> None:
        context = _context()

        context.declare_domain_record_external_authority(
            mode_id="remote",
            provider_id=PROVIDER_ID,
            connection_type_id=CONNECTION_TYPE_ID,
        )

        self.assertEqual(context.domain_record_external_authorities, (_descriptor(),))
        authorities, error = typed_domain_record_external_authorities_from_context(context)
        self.assertIsNone(error)
        self.assertEqual(authorities, (_descriptor(),))

    def test_generic_registration_rejects_deferred_plugin_local_authority(self) -> None:
        context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)

        with self.assertRaisesRegex(CapabilityRegistrationError, "deferred specialized"):
            context.provide_capability(
                provider_id="example.records.plugin_local",
                capability_name=DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                handler=context_handler,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_rejects_wrong_risk_contextless_and_duplicate_provider(self) -> None:
        cases = (
            (RiskClass.MEDIUM, context_handler),
            (RiskClass.HIGH, contextless_handler),
        )
        for risk, handler in cases:
            with self.subTest(risk=risk, handler=handler.__name__):
                context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
                context.provide_capability(
                    provider_id=PROVIDER_ID,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    risk_class=risk,
                    handler=handler,
                )
                with self.assertRaises(CapabilityRegistrationError):
                    context.declare_domain_record_external_authority(
                        mode_id="remote",
                        provider_id=PROVIDER_ID,
                        connection_type_id=CONNECTION_TYPE_ID,
                    )
                self.assertEqual(context.domain_record_external_authorities, ())

        context = _context()
        context.declare_domain_record_external_authority(
            mode_id="remote",
            provider_id=PROVIDER_ID,
            connection_type_id=CONNECTION_TYPE_ID,
        )
        with self.assertRaises(CapabilityRegistrationError):
            context.declare_domain_record_external_authority(
                mode_id="remote_2",
                provider_id=PROVIDER_ID,
                connection_type_id=CONNECTION_TYPE_ID,
            )

    def test_runtime_contract_requires_exact_manifest_provider_handler_and_sidecar(self) -> None:
        context = _context()
        context.declare_domain_record_external_authority(
            mode_id="remote",
            provider_id=PROVIDER_ID,
            connection_type_id=CONNECTION_TYPE_ID,
        )

        error = validate_domain_record_external_authority_runtime_contract(
            _activated(),
            providers=context.provider_descriptors,
            handlers=context.provider_handlers,
            sidecars=(_sidecar(),),
            authorities=context.domain_record_external_authorities,
        )

        self.assertIsNone(error)
        for label, sidecars, authorities in (
            ("missing sidecar", (), context.domain_record_external_authorities),
            ("missing authority", (_sidecar(),), ()),
            (
                "wrong connection",
                (_sidecar(),),
                (
                    DomainRecordExternalAuthorityDescriptor(
                        mode_id="remote",
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PLUGIN_ID,
                        data_egress_class="user_owned_remote",
                        connection_type_id="example.other_database",
                    ),
                ),
            ),
        ):
            with self.subTest(label=label):
                self.assertIsNotNone(
                    validate_domain_record_external_authority_runtime_contract(
                        _activated(),
                        providers=context.provider_descriptors,
                        handlers=context.provider_handlers,
                        sidecars=sidecars,
                        authorities=authorities,
                    )
                )


def _context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
        handler=context_handler,
    )
    return context


def _descriptor() -> DomainRecordExternalAuthorityDescriptor:
    return DomainRecordExternalAuthorityDescriptor(
        mode_id="remote",
        provider_id=PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        data_egress_class="user_owned_remote",
        connection_type_id=CONNECTION_TYPE_ID,
    )


def _authority() -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            DomainRecordAuthorityModeDeclaration(
                id="remote",
                kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                provider_id=PROVIDER_ID,
                connection_type_id=CONNECTION_TYPE_ID,
            ),
        ),
    )


def _activated() -> SimpleNamespace:
    return SimpleNamespace(
        plugin_id=PLUGIN_ID,
        manifest=SimpleNamespace(domain_record_authority=_authority()),
    )


def _sidecar() -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        activated_manifest_digest="sha256:" + "1" * 64,
        runtime_artifact_revision="sha256:" + "2" * 64,
        steward_plugin_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
        contract_digest=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    )


if __name__ == "__main__":
    unittest.main()
