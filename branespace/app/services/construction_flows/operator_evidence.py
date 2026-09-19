"""Selected ADR-117 source and ADR-118 runtime evidence for one operator."""

from __future__ import annotations

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionOperatorRuntimeIdentity,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord


def _selected_source_records(
    records: tuple[SourcePluginRecord, ...],
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> tuple[SourcePluginRecord, ...]:
    if (
        type(records) is not tuple
        or not 1 <= len(records) <= 2
        or any(type(record) is not SourcePluginRecord for record in records)
    ):
        raise ValueError
    selected_ids = {operator.provider_plugin_id, operator.operator_contract.steward_id}
    if {record.manifest.id for record in records} != selected_ids:
        raise ValueError
    selected: list[SourcePluginRecord] = []
    for plugin_id in sorted(selected_ids):
        matches = tuple(record for record in records if record.manifest.id == plugin_id)
        if len(matches) != 1:
            raise ValueError
        selected.append(matches[0])
    return tuple(selected)


def _provider_record(
    records: tuple[SourcePluginRecord, ...],
    operator: ConstructionOperatorRuntimeIdentity,
) -> SourcePluginRecord:
    matches = tuple(
        record for record in records if record.manifest.id == operator.provider_plugin_id
    )
    if len(matches) != 1:
        raise ValueError
    return matches[0]


def _selected_contract_evidence(
    records: tuple[SourcePluginRecord, ...],
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> tuple[DeclaredCapabilityContractPackage, DeclaredCapabilityContractReference]:
    catalog = DeclaredCapabilityContractCatalog.from_source_records(records)
    contract = operator.operator_contract
    packages = tuple(
        package
        for package in catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.capability_name,
            package.contract_digest,
        )
        == (
            contract.steward_id,
            contract.contract_id,
            operator.capability_name,
            contract.contract_digest.value,
        )
    )
    if len(packages) != 1 or type(packages[0]) is not DeclaredCapabilityContractPackage:
        raise ValueError
    package = packages[0]
    _require_contract_package_integrity(package)
    references = tuple(
        reference
        for reference in catalog.references()
        if (
            reference.declaring_plugin_id,
            reference.direction,
            reference.capability_name,
            reference.declared_steward_plugin_id,
            reference.contract_id,
            reference.declared_contract_digest,
        )
        == (
            operator.provider_plugin_id,
            CapabilityContractReferenceDirection.PROVIDES,
            operator.capability_name,
            contract.steward_id,
            contract.contract_id,
            contract.contract_digest.value,
        )
    )
    if len(references) != 1 or type(references[0]) is not DeclaredCapabilityContractReference:
        raise ValueError
    reference = references[0]
    if (
        not reference.reference_resolved
        or reference.failure_codes != ()
        or reference.available_contract_digest != contract.contract_digest.value
    ):
        raise ValueError
    return package, reference


def _require_contract_package_integrity(package: DeclaredCapabilityContractPackage) -> None:
    semantic_profile = CapabilityContractSemanticProfile(
        profile_id=package.profile_id,
        media_type=package.media_type,
        document=package.semantic_profile_document,
    )
    request_schema = CapabilityContractSchema(
        schema_id=package.request_schema_id,
        schema_language=package.request_schema_language,
        schema=package.request_schema,
    )
    response_schema = CapabilityContractSchema(
        schema_id=package.response_schema_id,
        schema_language=package.response_schema_language,
        schema=package.response_schema,
    )
    # The V1 construction handler boundary always transmits one exact JSON
    # object envelope in each direction.  ADR-117 also permits scalar and
    # array roots, so reject those otherwise-valid packages while binding,
    # before a source is allowed to yield X0.
    if (
        request_schema.schema.get("type") != "object"
        or response_schema.schema.get("type") != "object"
    ):
        raise ValueError
    reconstructed = CapabilityContractPackage(
        contract_id=package.contract_id,
        capability_name=package.capability_name,
        semantic_profile=semantic_profile,
        request_schema=request_schema,
        response_schema=response_schema,
    )
    if (
        capability_semantic_profile_digest(
            steward_plugin_id=package.declared_steward_plugin_id,
            capability_name=package.capability_name,
            profile=semantic_profile,
        )
        != package.semantic_profile_digest
        or capability_contract_schema_digest(
            steward_plugin_id=package.declared_steward_plugin_id,
            capability_name=package.capability_name,
            schema_role=CapabilityContractSchemaRole.REQUEST,
            schema=request_schema,
        )
        != package.request_schema_digest
        or capability_contract_schema_digest(
            steward_plugin_id=package.declared_steward_plugin_id,
            capability_name=package.capability_name,
            schema_role=CapabilityContractSchemaRole.RESPONSE,
            schema=response_schema,
        )
        != package.response_schema_digest
        or capability_contract_digest(
            steward_plugin_id=package.declared_steward_plugin_id,
            package=reconstructed,
        )
        != package.contract_digest
    ):
        raise ValueError


def _exact_provider(
    runtime: PluginRuntimeLoadingResult,
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> ActiveCapabilityProviderDescriptor:
    registry = runtime.active_capabilities
    matches = tuple(
        provider
        for provider in registry.descriptors_for(operator.capability_name)
        if (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
            provider.risk_class,
        )
        == (
            operator.provider_id,
            operator.provider_plugin_id,
            operator.capability_name,
            operator.risk_class,
        )
    )
    if (
        not registry.sealed
        or len(matches) != 1
        or type(matches[0]) is not ActiveCapabilityProviderDescriptor
    ):
        raise ValueError
    return matches[0]


def _exact_activation(
    runtime: PluginRuntimeLoadingResult,
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        activation
        for activation in runtime.activated_manifest_digests
        if getattr(activation, "plugin_id", None) == operator.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActivatedPluginManifestDigest:
        raise ValueError
    activation = matches[0]
    if (
        activation.manifest_digest != operator.activated_manifest_digest.value
        or activation.runtime_artifact_revision != operator.runtime_artifact_revision.value
    ):
        raise ValueError
    return activation


def _exact_sidecar(
    runtime: PluginRuntimeLoadingResult,
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> ProviderContractSidecarResult:
    contract = operator.operator_contract
    matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if (
            getattr(sidecar, "provider_id", None),
            getattr(sidecar, "provider_plugin_id", None),
            getattr(sidecar, "capability_name", None),
            getattr(sidecar, "steward_plugin_id", None),
            getattr(sidecar, "contract_id", None),
            getattr(sidecar, "contract_digest", None),
        )
        == (
            operator.provider_id,
            operator.provider_plugin_id,
            operator.capability_name,
            contract.steward_id,
            contract.contract_id,
            contract.contract_digest.value,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise ValueError
    sidecar = matches[0]
    if (
        sidecar.activated_manifest_digest != operator.activated_manifest_digest.value
        or sidecar.runtime_artifact_revision != operator.runtime_artifact_revision.value
    ):
        raise ValueError
    return sidecar


def _exact_handler(
    runtime: PluginRuntimeLoadingResult,
    *,
    operator: ConstructionOperatorRuntimeIdentity,
) -> ProviderHandlerReference:
    matches = tuple(
        handler
        for handler in runtime.provider_handlers
        if (
            getattr(handler, "provider_id", None),
            getattr(handler, "provider_plugin_id", None),
            getattr(handler, "capability_name", None),
        )
        == (operator.provider_id, operator.provider_plugin_id, operator.capability_name)
    )
    if (
        len(matches) != 1
        or type(matches[0]) is not ProviderHandlerReference
        or matches[0].accepts_context is not False
    ):
        raise ValueError
    return matches[0]
