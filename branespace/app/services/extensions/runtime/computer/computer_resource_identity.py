"""Construct and compare exact mounted computer resource identities."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from uuid import RFC_4122, UUID

from branespace.app.runtime.computer.host import ComputerHostFacts
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)

from ..facets.computer_facets import ComputerProviderRuntimeFacet

if TYPE_CHECKING:
    from .computer_mount_state import _MountedComputerResource

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def _seal_resource(
    *,
    host_generation_id: str,
    resource_reference: str,
    facet: ComputerProviderRuntimeFacet,
    declaration: ComputerResourceDescriptorDeclaration,
    host_facts: ComputerHostFacts,
) -> ComputerResourceMountedSeal:
    sidecar = facet.contract_sidecar
    return seal_mounted_computer_resource(
        host_generation_id=host_generation_id,
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=facet.provider_id,
        provider_plugin_id=facet.provider_plugin_id,
        capability_name=facet.capability_name,
        risk_class=facet.provider.risk_class.value,
        activated_manifest_digest=facet.activated_manifest_digest,
        runtime_artifact_revision=facet.runtime_artifact_revision,
        contract_steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
        runtime_sidecar_steward_plugin_id=sidecar.steward_plugin_id,
        runtime_sidecar_contract_id=sidecar.contract_id,
        runtime_sidecar_contract_digest=sidecar.contract_digest,
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family=host_facts.platform_family,
        host_platform_release=host_facts.platform_release,
        host_platform_build=host_facts.platform_build,
        host_architecture=host_facts.architecture,
    )


def _host_facts_match_resource(
    facts: ComputerHostFacts, resource: _MountedComputerResource
) -> bool:
    descriptor = resource.mounted_resource.descriptor
    return (
        facts.platform_family,
        facts.platform_release,
        facts.platform_build,
        facts.architecture,
    ) == (
        descriptor.platform_family,
        descriptor.platform_release,
        descriptor.platform_build,
        descriptor.architecture,
    )


def _canonical_uuid(value: object) -> str:
    if type(value) is not str:
        raise ValueError("value must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except ValueError, AttributeError:
        raise ValueError("value must be a canonical UUID.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("value must be a canonical UUID.")
    return value
