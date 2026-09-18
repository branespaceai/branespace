from __future__ import annotations

import dataclasses
import unittest

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    computer_execution_binding_digest,
    parse_computer_execution_binding,
    revalidate_computer_execution_binding,
    revalidate_computer_execution_binding_against_mounted_resource,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    parse_computer_execution_direct_policy,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    computer_resource_physical_lock_id,
    computer_resource_principal_digest,
    inspect_computer_resource,
    parse_computer_resource_inspection_record,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
    COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)
from tests.support.computer.resources.bindings import (
    _HOST_GENERATION_ID,
    _OTHER_RESOURCE_REFERENCE,
    _binding,
    _mounted_resource,
    _windows_declaration,
)
from tests.support.computer.resources.descriptors import (
    _ARTIFACT_REVISION,
    _MANIFEST_DIGEST,
    _RESOURCE_REFERENCE,
    _declaration,
    _descriptor,
    _limits,
)


class ComputerResourceBindingDomainTests(unittest.TestCase):
    def test_policy_and_digest_envelopes_are_exact(self) -> None:
        limits = _limits()
        policy = seal_computer_execution_direct_policy(limits=limits)

        self.assertEqual(
            computer_execution_limits_digest(limits),
            "sha256:c8b058b36ad15bdc1f27293b2816e73ae7b3af86c8e014c9ef4ba8525adcee5d",
        )
        self.assertEqual(
            computer_execution_policy_digest(policy),
            "sha256:b8eb598c0be5bd1a3a40dc2862c564524c9e06f669b9f049ba1aa3d428ad1486",
        )
        self.assertEqual(policy.digest, computer_execution_policy_digest(policy))
        self.assertEqual(policy.allowed_origins, ("local.cli", "local.http"))
        self.assertEqual(policy.challenge_lifetime_seconds, 300)
        self.assertEqual(policy.limits_digest, limits.digest)
        self.assertEqual(parse_computer_execution_direct_policy(policy.payload), policy)
        self.assertFalse(hasattr(policy, "__dict__"))
        self.assertEqual(repr(policy), "<Computer execution direct policy>")
        with self.assertRaises(TypeError):
            ComputerExecutionDirectPolicy()

        changed = seal_computer_execution_direct_policy(
            limits=_limits(deadline_milliseconds=119_999)
        )
        self.assertNotEqual(changed.digest, policy.digest)
        invalid = dict(policy.payload)
        invalid["allowed_origins"] = ["local.http", "local.cli"]
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_direct_policy(invalid)
        unknown = dict(policy.payload)
        unknown["limit_override"] = 1
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_direct_policy(unknown)

    def test_principal_and_physical_lock_fixed_vectors(self) -> None:
        self.assertEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
            "sha256:987db4bd6e0a32594bb7135f1ce54d3459ee44211b567d7f1b5d15c29b5633e3",
        )
        self.assertEqual(
            computer_resource_physical_lock_id(),
            "sha256:336d08b0ecda9beed8477b4d8a0bd5374641d407e4ae9e36b0846d75e06675cc",
        )
        self.assertNotEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-502",
            ),
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
        )

    def test_binding_is_private_closed_self_sealed_and_sidecar_exact(self) -> None:
        binding = _binding()
        parsed = parse_computer_execution_binding(binding.payload)

        self.assertEqual(parsed, binding)
        self.assertIs(revalidate_computer_execution_binding(binding), binding)
        self.assertEqual(binding.digest, computer_execution_binding_digest(binding))
        self.assertEqual(
            binding.digest,
            "sha256:f626e8efc38c107acba1267fbee1545c59d22f5f48c51914de37b74601c7fdba",
        )
        self.assertEqual(
            set(binding.payload),
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )
        self.assertFalse(hasattr(binding, "__dict__"))
        self.assertEqual(repr(binding), "<Computer execution binding>")
        with self.assertRaises(TypeError):
            ComputerExecutionBinding()

        tampered = dict(binding.payload)
        tampered["provider_id"] = "provider.local.tampered"
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_binding(tampered)
        unknown = dict(binding.payload)
        unknown["request"] = {"executable": "/bin/sh"}
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_binding(unknown)

    def test_binding_revalidation_requires_exact_fresh_mounted_resource(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        binding = _binding(mounted_resource=mounted_resource)

        self.assertIs(
            revalidate_computer_execution_binding_against_mounted_resource(
                binding,
                mounted_resource=mounted_resource,
                declaration=declaration,
            ),
            binding,
        )

        for drifted_declaration in (
            _declaration(display_label="Drifted label"),
            _declaration(provider_resource_id="drifted.current_host"),
            _declaration(provider_principal_revision="drifted-provider-principal"),
        ):
            with (
                self.subTest(drifted_declaration=drifted_declaration),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                revalidate_computer_execution_binding_against_mounted_resource(
                    binding,
                    mounted_resource=mounted_resource,
                    declaration=drifted_declaration,
                )

    def test_binding_revalidation_rejects_every_mounted_identity_drift(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        windows_mounted_resource = seal_mounted_computer_resource(
            host_generation_id=_HOST_GENERATION_ID,
            declaration=_windows_declaration(),
            resource_reference=_RESOURCE_REFERENCE,
            provider_id="provider.local.windows",
            provider_plugin_id="ai.branespace.computer.local",
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=_ARTIFACT_REVISION,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
            contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST),
            runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
            runtime_sidecar_contract_id=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            ),
            runtime_sidecar_contract_digest=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            ),
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
            host_platform_family="windows",
            host_platform_release="11",
            host_platform_build="26100",
            host_architecture="amd64",
        )
        drifted_mounts = (
            _mounted_resource(
                declaration=declaration,
                host_generation_id="00000000-0000-4000-8000-000000000003",
            ),
            _mounted_resource(
                declaration=declaration,
                provider_id="provider.local.beta",
            ),
            _mounted_resource(
                declaration=declaration,
                provider_plugin_id="ai.branespace.computer.alternative",
            ),
            _mounted_resource(
                declaration=declaration,
                activated_manifest_digest="sha256:" + ("3" * 64),
            ),
            _mounted_resource(
                declaration=declaration,
                runtime_artifact_revision="sha256:" + ("4" * 64),
            ),
            _mounted_resource(
                declaration=declaration,
                resource_reference=_OTHER_RESOURCE_REFERENCE,
            ),
            _mounted_resource(
                declaration=_declaration(provider_resource_id="alternative.current_host"),
            ),
            _mounted_resource(
                declaration=_declaration(display_label="Alternative label"),
            ),
            _mounted_resource(
                declaration=_declaration(
                    limits=_limits(deadline_milliseconds=119_999),
                ),
            ),
            windows_mounted_resource,
        )

        for drifted_mount in drifted_mounts:
            drifted_binding = _binding(mounted_resource=drifted_mount)
            with (
                self.subTest(drifted_binding=drifted_binding),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                revalidate_computer_execution_binding_against_mounted_resource(
                    drifted_binding,
                    mounted_resource=mounted_resource,
                    declaration=declaration,
                )

    def test_provider_aliases_share_one_physical_lock_but_not_one_binding(self) -> None:
        alpha = _binding()
        beta_declaration = _declaration(provider_resource_id="alternative.current_host")
        beta = _binding(
            declaration=beta_declaration,
            provider_id="provider.local.beta",
            provider_plugin_id="ai.branespace.computer.alternative",
        )
        changed_principal = _binding(host_principal_revision="host-user-502")

        self.assertEqual(alpha.physical_resource_lock_id, beta.physical_resource_lock_id)
        self.assertEqual(
            alpha.physical_resource_lock_id,
            changed_principal.physical_resource_lock_id,
        )
        self.assertNotEqual(alpha.binding_digest, beta.binding_digest)
        self.assertEqual(beta.provider_resource_id, beta_declaration.provider_resource_id)
        self.assertNotEqual(alpha.principal_digest, changed_principal.principal_digest)
        self.assertNotEqual(alpha.binding_digest, changed_principal.binding_digest)

    def test_raw_principal_values_never_enter_safe_or_durable_values(self) -> None:
        provider_revision = "provider-sensitive-principal-revision"
        host_revision = "host-sensitive-principal-revision"
        declaration = _declaration(provider_principal_revision=provider_revision)
        mounted_resource = _mounted_resource(declaration=declaration)
        descriptor = mounted_resource.descriptor
        binding = _binding(
            mounted_resource=mounted_resource,
            host_principal_revision=host_revision,
        )
        policy = seal_computer_execution_direct_policy(limits=descriptor.limits)

        serialized = b"\n".join(
            (
                canonical_json_bytes(descriptor.payload),
                canonical_json_bytes(binding.payload),
                canonical_json_bytes(policy.payload),
                canonical_json_bytes(descriptor.limits.payload),
            )
        )
        self.assertNotIn(provider_revision.encode(), serialized)
        self.assertNotIn(host_revision.encode(), serialized)
        self.assertNotIn(
            "provider_principal_revision",
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )
        self.assertNotIn(
            "host_principal_revision",
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )

    def test_readiness_precedence_and_closed_inspection(self) -> None:
        descriptor = _descriptor()
        cases = (
            (
                dict(
                    resource_quarantined=True,
                    handler_present=False,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=False,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=True,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=True,
                    supervisor_available=True,
                ),
                None,
            ),
        )
        for kwargs, expected_code in cases:
            with self.subTest(kwargs=kwargs):
                record = inspect_computer_resource(descriptor, **kwargs)
                self.assertEqual(record.unavailable_code, expected_code)
                self.assertEqual(record.execution_ready, expected_code is None)
                self.assertEqual(
                    parse_computer_resource_inspection_record(record.payload),
                    record,
                )

        self.assertFalse(hasattr(record, "__dict__"))
        self.assertEqual(repr(record), "<Computer resource inspection record>")
        with self.assertRaises(TypeError):
            ComputerResourceInspectionRecord()
        invalid = dict(record.payload)
        invalid["execution_ready"] = False
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_resource_inspection_record(invalid)

    def test_descriptor_and_binding_digest_vectors(self) -> None:
        mounted_resource = _mounted_resource()
        descriptor = mounted_resource.descriptor
        binding = _binding(mounted_resource=mounted_resource)

        self.assertEqual(
            descriptor.digest,
            "sha256:7d64ce62f8bff0672b03fa103c832acf8ec1235bc31b65da534675c5f9c740c3",
        )
        self.assertEqual(descriptor.descriptor_revision, descriptor.digest)
        self.assertEqual(
            binding.digest,
            "sha256:f626e8efc38c107acba1267fbee1545c59d22f5f48c51914de37b74601c7fdba",
        )

    def test_resource_and_generation_uuids_require_rfc_4122_variant(self) -> None:
        non_rfc_uuid = "00000000-0000-0000-0000-000000000005"
        with self.assertRaises(ComputerResourceBindingValidationError):
            _descriptor(resource_reference=non_rfc_uuid)

        with self.assertRaises(ComputerResourceBindingValidationError):
            _mounted_resource(host_generation_id=non_rfc_uuid)


if __name__ == "__main__":
    unittest.main()
