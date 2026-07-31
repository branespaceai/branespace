from __future__ import annotations

from typing import Any

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    _limits_value,
    _snapshot_limits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
    _affordances_value,
    _shell_profile_value,
    _snapshot_affordances,
    _snapshot_computer_resource_descriptor_declaration,
    _snapshot_shell_profiles,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
    ComputerResourceMountedSeal,
    _new_descriptor,
    _new_mounted_seal,
    _validate_descriptor,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
    COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    ComputerResourceBindingValidationError,
    _platform_contract,
    _require_identifier,
    _require_literal,
    _require_platform_family,
    _require_platform_field,
    _require_sha256,
    _require_uuid,
    _sha256_envelope,
)


def _seal_computer_resource_parts(
    *,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> tuple[
    ComputerResourceDescriptor,
    ComputerResourceDescriptorDeclaration,
    str,
    str,
    str,
    str,
    tuple[str, str, str],
]:
    """Snapshot untrusted declaration state and validate exact runtime evidence."""

    declaration = _snapshot_computer_resource_descriptor_declaration(declaration)
    provider_id = _require_identifier("provider_id", provider_id)
    provider_plugin_id = _require_identifier("provider_plugin_id", provider_plugin_id)
    _require_literal("capability_name", capability_name, COMPUTER_EXECUTE_CAPABILITY_NAME)
    _require_literal("risk_class", risk_class, COMPUTER_EXECUTION_DIRECT_RISK_CLASS)
    activated_manifest_digest = _require_sha256(
        "activated_manifest_digest",
        activated_manifest_digest,
    )
    runtime_artifact_revision = _require_sha256(
        "runtime_artifact_revision",
        runtime_artifact_revision,
    )

    platform = _require_platform_family(host_platform_family)
    release = _require_platform_field(
        "host_platform_release",
        host_platform_release,
        empty=False,
    )
    build = _require_platform_field(
        "host_platform_build",
        host_platform_build,
        empty=True,
    )
    architecture = _require_platform_field(
        "host_architecture",
        host_architecture,
        empty=False,
    )
    if (
        declaration.platform_family,
        declaration.platform_release,
        declaration.platform_build,
        declaration.architecture,
    ) != (platform, release, build, architecture):
        raise ComputerResourceBindingValidationError(
            "provider platform claims do not match trusted host facts."
        )

    expected_contract_id, expected_contract_digest, expected_transport = _platform_contract(
        platform
    )
    contract_tuple = (
        _require_identifier("contract_steward_plugin_id", contract_steward_plugin_id),
        _require_identifier("contract_id", contract_id),
        _require_sha256("contract_digest", contract_digest),
    )
    expected_tuple = (
        COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        expected_contract_id,
        expected_contract_digest,
    )
    if contract_tuple != expected_tuple:
        raise ComputerResourceBindingValidationError(
            "computer resource contract does not match the trusted platform."
        )
    sidecar_tuple = (
        _require_identifier(
            "runtime_sidecar_steward_plugin_id",
            runtime_sidecar_steward_plugin_id,
        ),
        _require_identifier("runtime_sidecar_contract_id", runtime_sidecar_contract_id),
        _require_sha256(
            "runtime_sidecar_contract_digest",
            runtime_sidecar_contract_digest,
        ),
    )
    if sidecar_tuple != contract_tuple:
        raise ComputerResourceBindingValidationError(
            "runtime sidecar must equal the exact source contract tuple."
        )
    _require_literal("argument_transport_id", argument_transport_id, expected_transport)

    semantic = {
        "schema_id": COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
        "display_label": declaration.display_label,
        "target_kind": COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        "platform_family": platform,
        "platform_release": release,
        "platform_build": build,
        "architecture": architecture,
        "contract_steward_plugin_id": contract_tuple[0],
        "contract_id": contract_tuple[1],
        "contract_digest": contract_tuple[2],
        "argument_transport_id": argument_transport_id,
        "shell_profiles": [_shell_profile_value(profile) for profile in declaration.shell_profiles],
        "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "affordances": _affordances_value(declaration.affordances),
        "limits": _limits_value(declaration.limits),
    }
    digest = _sha256_envelope(
        COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
        "descriptor",
        semantic,
    )
    descriptor = _new_descriptor(
        resource_reference=_require_uuid("resource_reference", resource_reference),
        descriptor_revision=digest,
        descriptor_digest=digest,
        display_label=declaration.display_label,
        target_kind=COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        platform_family=platform,
        platform_release=release,
        platform_build=build,
        architecture=architecture,
        contract_steward_plugin_id=contract_tuple[0],
        contract_id=contract_tuple[1],
        contract_digest=contract_tuple[2],
        argument_transport_id=argument_transport_id,
        shell_profiles=_snapshot_shell_profiles(
            declaration.shell_profiles,
            platform_family=platform,
        ),
        principal_class=COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        trust_class=COMPUTER_RESOURCE_TRUSTED_HOST,
        containment=COMPUTER_RESOURCE_CONTAINMENT_NONE,
        affordances=_snapshot_affordances(declaration.affordances),
        limits=_snapshot_limits(declaration.limits, platform_family=platform),
    )
    _validate_descriptor(descriptor)
    return (
        descriptor,
        declaration,
        provider_id,
        provider_plugin_id,
        activated_manifest_digest,
        runtime_artifact_revision,
        sidecar_tuple,
    )


def seal_computer_resource_descriptor(
    *,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> ComputerResourceDescriptor:
    """Author a deeply snapshotted provider-free descriptor for safe inspection only."""

    descriptor, *_ = _seal_computer_resource_parts(
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=runtime_sidecar_steward_plugin_id,
        runtime_sidecar_contract_id=runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=runtime_sidecar_contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=host_platform_family,
        host_platform_release=host_platform_release,
        host_platform_build=host_platform_build,
        host_architecture=host_architecture,
    )
    return descriptor


def seal_mounted_computer_resource(
    *,
    host_generation_id: str,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> ComputerResourceMountedSeal:
    """Retain the exact private declaration association for one mounted generation."""

    (
        descriptor,
        declaration_snapshot,
        provider_id,
        provider_plugin_id,
        activated_manifest_digest,
        runtime_artifact_revision,
        sidecar_tuple,
    ) = _seal_computer_resource_parts(
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=runtime_sidecar_steward_plugin_id,
        runtime_sidecar_contract_id=runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=runtime_sidecar_contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=host_platform_family,
        host_platform_release=host_platform_release,
        host_platform_build=host_platform_build,
        host_architecture=host_architecture,
    )
    return _new_mounted_seal(
        descriptor=descriptor,
        declaration_snapshot=declaration_snapshot,
        host_generation_id=_require_uuid("host_generation_id", host_generation_id),
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        runtime_sidecar_steward_plugin_id=sidecar_tuple[0],
        runtime_sidecar_contract_id=sidecar_tuple[1],
        runtime_sidecar_contract_digest=sidecar_tuple[2],
    )


def revalidate_mounted_computer_resource(
    value: Any,
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
) -> ComputerResourceMountedSeal:
    """Revalidate one host seal and optionally require exact resolver re-resolution."""

    if type(value) is not ComputerResourceMountedSeal:
        raise ComputerResourceBindingValidationError(
            "mounted resource must be a ComputerResourceMountedSeal."
        )
    _require_uuid("host_generation_id", value._host_generation_id)
    revalidate_computer_resource_descriptor(value._descriptor)
    declaration_snapshot = _snapshot_computer_resource_descriptor_declaration(
        value._declaration_snapshot
    )
    expected_descriptor = seal_computer_resource_descriptor(
        declaration=declaration_snapshot,
        resource_reference=value._descriptor.resource_reference,
        provider_id=value._provider_id,
        provider_plugin_id=value._provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
        activated_manifest_digest=value._activated_manifest_digest,
        runtime_artifact_revision=value._runtime_artifact_revision,
        contract_steward_plugin_id=value._descriptor.contract_steward_plugin_id,
        contract_id=value._descriptor.contract_id,
        contract_digest=value._descriptor.contract_digest,
        runtime_sidecar_steward_plugin_id=(value._runtime_sidecar_steward_plugin_id),
        runtime_sidecar_contract_id=value._runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=value._runtime_sidecar_contract_digest,
        argument_transport_id=value._descriptor.argument_transport_id,
        host_platform_family=value._descriptor.platform_family,
        host_platform_release=value._descriptor.platform_release,
        host_platform_build=value._descriptor.platform_build,
        host_architecture=value._descriptor.architecture,
    )
    if expected_descriptor != value._descriptor:
        raise ComputerResourceBindingValidationError("mounted resource seal is invalid.")
    if declaration is not None:
        current = _snapshot_computer_resource_descriptor_declaration(declaration)
        if current != declaration_snapshot:
            raise ComputerResourceBindingValidationError(
                "resolved declaration drifted from the mounted resource seal."
            )
    return value
