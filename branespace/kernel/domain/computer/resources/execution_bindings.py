from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    computer_execution_direct_policy_digest,
    computer_execution_limits_digest,
    revalidate_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
    computer_resource_physical_lock_id,
    computer_resource_principal_digest,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    _BINDING_FIELDS,
    COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    ComputerResourceBindingValidationError,
    _closed_object,
    _platform_contract,
    _require_identifier,
    _require_literal,
    _require_platform_family,
    _require_sha256,
    _require_uuid,
    _sha256_envelope,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    revalidate_mounted_computer_resource,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionBinding:
    schema_id: str
    profile_id: str
    capability_name: str
    host_generation_id: str
    provider_id: str
    provider_plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    runtime_sidecar_steward_plugin_id: str
    runtime_sidecar_contract_id: str
    runtime_sidecar_contract_digest: str
    resource_reference: str
    provider_resource_id: str
    resource_descriptor_revision: str
    resource_descriptor_digest: str
    physical_resource_lock_id: str
    platform_family: str
    principal_class: str
    principal_digest: str
    trust_class: str
    containment: str
    policy_digest: str
    limits_digest: str
    binding_digest: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionBinding values must be host-sealed.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_binding_value(self))

    @property
    def digest(self) -> str:
        return self.binding_digest

    def __repr__(self) -> str:
        return "<Computer execution binding>"


def seal_computer_execution_binding(
    *,
    mounted_resource: ComputerResourceMountedSeal,
    policy: ComputerExecutionDirectPolicy,
    host_principal_revision: str,
) -> ComputerExecutionBinding:
    """Seal private runtime provenance without retaining either raw principal revision."""

    mounted_resource = revalidate_mounted_computer_resource(mounted_resource)
    descriptor = mounted_resource._descriptor
    declaration = mounted_resource._declaration_snapshot
    revalidate_computer_execution_direct_policy(policy)
    limits_digest = computer_execution_limits_digest(descriptor.limits)
    if policy.limits_digest != limits_digest:
        raise ComputerResourceBindingValidationError(
            "policy limits do not equal the resource limits."
        )
    sidecar_tuple = (
        mounted_resource._runtime_sidecar_steward_plugin_id,
        mounted_resource._runtime_sidecar_contract_id,
        _require_sha256(
            "runtime_sidecar_contract_digest",
            mounted_resource._runtime_sidecar_contract_digest,
        ),
    )
    descriptor_contract = (
        descriptor.contract_steward_plugin_id,
        descriptor.contract_id,
        descriptor.contract_digest,
    )
    if sidecar_tuple != descriptor_contract:
        raise ComputerResourceBindingValidationError(
            "runtime sidecar must equal the descriptor contract."
        )
    principal_digest = computer_resource_principal_digest(
        platform_family=descriptor.platform_family,
        host_principal_revision=host_principal_revision,
    )
    values: dict[str, Any] = {
        "schema_id": COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
        "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        "capability_name": COMPUTER_EXECUTE_CAPABILITY_NAME,
        "host_generation_id": mounted_resource._host_generation_id,
        "provider_id": _require_identifier(
            "provider_id",
            mounted_resource._provider_id,
        ),
        "provider_plugin_id": _require_identifier(
            "provider_plugin_id",
            mounted_resource._provider_plugin_id,
        ),
        "activated_manifest_digest": _require_sha256(
            "activated_manifest_digest",
            mounted_resource._activated_manifest_digest,
        ),
        "runtime_artifact_revision": _require_sha256(
            "runtime_artifact_revision",
            mounted_resource._runtime_artifact_revision,
        ),
        "contract_steward_plugin_id": descriptor.contract_steward_plugin_id,
        "contract_id": descriptor.contract_id,
        "contract_digest": descriptor.contract_digest,
        "runtime_sidecar_steward_plugin_id": sidecar_tuple[0],
        "runtime_sidecar_contract_id": sidecar_tuple[1],
        "runtime_sidecar_contract_digest": sidecar_tuple[2],
        "resource_reference": descriptor.resource_reference,
        "provider_resource_id": declaration.provider_resource_id,
        "resource_descriptor_revision": descriptor.descriptor_revision,
        "resource_descriptor_digest": descriptor.descriptor_digest,
        "physical_resource_lock_id": computer_resource_physical_lock_id(),
        "platform_family": descriptor.platform_family,
        "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        "principal_digest": principal_digest,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "policy_digest": computer_execution_direct_policy_digest(policy),
        "limits_digest": limits_digest,
    }
    binding_digest = _sha256_envelope(
        COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
        "binding",
        values,
    )
    binding = _new_binding(**values, binding_digest=binding_digest)
    _validate_binding(binding)
    return binding


def parse_computer_execution_binding(value: Any) -> ComputerExecutionBinding:
    payload = _closed_object(value, _BINDING_FIELDS, "computer execution binding")
    binding = _new_binding(**payload)
    _validate_binding(binding)
    return binding


def revalidate_computer_execution_binding(value: Any) -> ComputerExecutionBinding:
    if type(value) is not ComputerExecutionBinding:
        raise ComputerResourceBindingValidationError("binding must be a ComputerExecutionBinding.")
    snapshot = parse_computer_execution_binding(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution binding is invalid.")
    return value


def revalidate_computer_execution_binding_against_mounted_resource(
    value: Any,
    *,
    mounted_resource: ComputerResourceMountedSeal,
    declaration: ComputerResourceDescriptorDeclaration,
) -> ComputerExecutionBinding:
    """Require one binding to equal the identity of one freshly resolved mount."""

    mounted_resource = revalidate_mounted_computer_resource(
        mounted_resource,
        declaration=declaration,
    )
    binding = revalidate_computer_execution_binding(value)
    descriptor = mounted_resource._descriptor
    mounted_declaration = mounted_resource._declaration_snapshot
    expected = (
        COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
        mounted_resource._host_generation_id,
        mounted_resource._provider_id,
        mounted_resource._provider_plugin_id,
        mounted_resource._activated_manifest_digest,
        mounted_resource._runtime_artifact_revision,
        descriptor.contract_steward_plugin_id,
        descriptor.contract_id,
        descriptor.contract_digest,
        mounted_resource._runtime_sidecar_steward_plugin_id,
        mounted_resource._runtime_sidecar_contract_id,
        mounted_resource._runtime_sidecar_contract_digest,
        descriptor.resource_reference,
        mounted_declaration.provider_resource_id,
        descriptor.descriptor_revision,
        descriptor.descriptor_digest,
        computer_resource_physical_lock_id(),
        descriptor.platform_family,
        descriptor.principal_class,
        descriptor.trust_class,
        descriptor.containment,
        computer_execution_limits_digest(descriptor.limits),
    )
    observed = (
        binding.profile_id,
        binding.capability_name,
        binding.host_generation_id,
        binding.provider_id,
        binding.provider_plugin_id,
        binding.activated_manifest_digest,
        binding.runtime_artifact_revision,
        binding.contract_steward_plugin_id,
        binding.contract_id,
        binding.contract_digest,
        binding.runtime_sidecar_steward_plugin_id,
        binding.runtime_sidecar_contract_id,
        binding.runtime_sidecar_contract_digest,
        binding.resource_reference,
        binding.provider_resource_id,
        binding.resource_descriptor_revision,
        binding.resource_descriptor_digest,
        binding.physical_resource_lock_id,
        binding.platform_family,
        binding.principal_class,
        binding.trust_class,
        binding.containment,
        binding.limits_digest,
    )
    if observed != expected:
        raise ComputerResourceBindingValidationError(
            "computer execution binding does not match the mounted resource."
        )
    return binding


def computer_execution_binding_digest(binding: ComputerExecutionBinding) -> str:
    revalidate_computer_execution_binding(binding)
    return _computer_execution_binding_digest_unchecked(binding)


def _validate_binding(binding: ComputerExecutionBinding) -> None:
    if type(binding) is not ComputerExecutionBinding:
        raise ComputerResourceBindingValidationError("binding must be a ComputerExecutionBinding.")
    _require_literal(
        "schema_id",
        binding.schema_id,
        COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
    )
    _require_literal("profile_id", binding.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal(
        "capability_name",
        binding.capability_name,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
    )
    _require_uuid("host_generation_id", binding.host_generation_id)
    _require_identifier("provider_id", binding.provider_id)
    _require_identifier("provider_plugin_id", binding.provider_plugin_id)
    _require_sha256("activated_manifest_digest", binding.activated_manifest_digest)
    _require_sha256("runtime_artifact_revision", binding.runtime_artifact_revision)
    platform = _require_platform_family(binding.platform_family)
    expected_contract_id, expected_contract_digest, _ = _platform_contract(platform)
    contract_tuple = (
        _require_identifier(
            "contract_steward_plugin_id",
            binding.contract_steward_plugin_id,
        ),
        _require_identifier("contract_id", binding.contract_id),
        _require_sha256("contract_digest", binding.contract_digest),
    )
    if contract_tuple != (
        COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        expected_contract_id,
        expected_contract_digest,
    ):
        raise ComputerResourceBindingValidationError(
            "binding contract does not match platform_family."
        )
    sidecar_tuple = (
        _require_identifier(
            "runtime_sidecar_steward_plugin_id",
            binding.runtime_sidecar_steward_plugin_id,
        ),
        _require_identifier(
            "runtime_sidecar_contract_id",
            binding.runtime_sidecar_contract_id,
        ),
        _require_sha256(
            "runtime_sidecar_contract_digest",
            binding.runtime_sidecar_contract_digest,
        ),
    )
    if sidecar_tuple != contract_tuple:
        raise ComputerResourceBindingValidationError(
            "binding runtime sidecar does not equal its source contract."
        )
    _require_uuid("resource_reference", binding.resource_reference)
    _require_identifier("provider_resource_id", binding.provider_resource_id)
    revision = _require_sha256(
        "resource_descriptor_revision",
        binding.resource_descriptor_revision,
    )
    descriptor_digest = _require_sha256(
        "resource_descriptor_digest",
        binding.resource_descriptor_digest,
    )
    if revision != descriptor_digest:
        raise ComputerResourceBindingValidationError(
            "resource descriptor revision must equal its digest."
        )
    if (
        _require_sha256("physical_resource_lock_id", binding.physical_resource_lock_id)
        != computer_resource_physical_lock_id()
    ):
        raise ComputerResourceBindingValidationError(
            "physical_resource_lock_id is not the v1 alias-collapsed identity."
        )
    _require_literal(
        "principal_class",
        binding.principal_class,
        COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    )
    _require_sha256("principal_digest", binding.principal_digest)
    _require_literal("trust_class", binding.trust_class, COMPUTER_RESOURCE_TRUSTED_HOST)
    _require_literal("containment", binding.containment, COMPUTER_RESOURCE_CONTAINMENT_NONE)
    _require_sha256("policy_digest", binding.policy_digest)
    _require_sha256("limits_digest", binding.limits_digest)
    digest = _require_sha256("binding_digest", binding.binding_digest)
    if _computer_execution_binding_digest_unchecked(binding) != digest:
        raise ComputerResourceBindingValidationError("binding digest is invalid.")


def _new_binding(**values: Any) -> ComputerExecutionBinding:
    binding = object.__new__(ComputerExecutionBinding)
    for field_name in _BINDING_FIELDS:
        if field_name not in values:
            raise ComputerResourceBindingValidationError(
                "computer execution binding fields are invalid."
            )
        object.__setattr__(binding, field_name, values[field_name])
    if set(values) != _BINDING_FIELDS:
        raise ComputerResourceBindingValidationError(
            "computer execution binding fields are invalid."
        )
    return binding


def _binding_value(binding: ComputerExecutionBinding) -> dict[str, Any]:
    return {field_name: getattr(binding, field_name) for field_name in _BINDING_FIELDS}


def _computer_execution_binding_digest_unchecked(
    binding: ComputerExecutionBinding,
) -> str:
    value = _binding_value(binding)
    del value["binding_digest"]
    return _sha256_envelope(
        COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
        "binding",
        value,
    )
