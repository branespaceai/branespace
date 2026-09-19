from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    ProviderContractSidecarResult,
    ProviderHandler,
    ProviderHandlerReference,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.capabilities.contract_primitives import IDENTIFIER_PATTERN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

__all__: tuple[str, ...] = ()
AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON = (
    "Memory-aware agent run outer prebinding unavailable."
)

_MAXIMUM_IDENTIFIER_UTF8_BYTES = 255

_MAXIMUM_MODEL_ID_UTF8_BYTES = 255

_MODEL_INFER_CONTRACT_IDENTITY = (
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_DIGEST,
)


class _AgentRunMemoryAwareOuterPrebindingUnavailable(RuntimeError):
    """Fixed host-only failure for unavailable outer-role evidence."""


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareSourceEvidence:
    app_home: Path
    source_roots: tuple[Path, ...]
    records: tuple[SourcePluginRecord, ...] = field(repr=False, compare=False)
    catalog: DeclaredCapabilityContractCatalog = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareAgentRoleEvidence:
    provider: ActiveCapabilityProviderDescriptor = field(repr=False, compare=False)
    provider_snapshot: ActiveCapabilityProviderDescriptor
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    handler_callable: ProviderHandler = field(repr=False, compare=False)
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    load_result: PluginRuntimeLoadResult = field(repr=False, compare=False)
    load_result_snapshot: PluginRuntimeLoadResult
    runtime_requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor = field(
        repr=False,
        compare=False,
    )
    runtime_requirement_snapshot: AgentRunMemoryAwareRuntimeRequirementDescriptor


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareModelRoleEvidence:
    provider: ActiveCapabilityProviderDescriptor = field(repr=False, compare=False)
    provider_snapshot: ActiveCapabilityProviderDescriptor
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    handler_callable: ProviderHandler = field(repr=False, compare=False)
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    load_result: PluginRuntimeLoadResult = field(repr=False, compare=False)
    load_result_snapshot: PluginRuntimeLoadResult
    authority: ModelInferenceProviderAuthorityDescriptor = field(repr=False, compare=False)
    authority_snapshot: ModelInferenceProviderAuthorityDescriptor
    contract_sidecar: ProviderContractSidecarResult = field(repr=False, compare=False)
    contract_sidecar_snapshot: ProviderContractSidecarResult
    model_id: str


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareOuterEvidence:
    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    loading_result: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    agent: _AgentRunMemoryAwareAgentRoleEvidence = field(repr=False)
    model: _AgentRunMemoryAwareModelRoleEvidence = field(repr=False)


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise _unavailable()
    roots = _canonical_source_roots(source_roots)
    if not roots or len(roots) != len(set(roots)) or any(not root.is_dir() for root in roots):
        raise _unavailable()
    return roots


def _canonical_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise _unavailable()
    return tuple(Path(root).expanduser().resolve() for root in source_roots)


def _snapshot_provider(
    provider: ActiveCapabilityProviderDescriptor,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )


def _snapshot_activation(
    activation: ActivatedPluginManifestDigest,
) -> ActivatedPluginManifestDigest:
    return ActivatedPluginManifestDigest(
        plugin_id=activation.plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )


def _snapshot_load_result(result: PluginRuntimeLoadResult) -> PluginRuntimeLoadResult:
    return PluginRuntimeLoadResult(
        plugin_id=result.plugin_id,
        state=result.state,
        detail=result.detail,
        provider_ids=tuple(result.provider_ids),
        provider_handler_ids=tuple(result.provider_handler_ids),
        provider_contract_sidecars=tuple(result.provider_contract_sidecars),
    )


def _snapshot_memory_aware_requirement(
    requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor,
) -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
    return AgentRunMemoryAwareRuntimeRequirementDescriptor.from_payload(requirement.payload)


def _snapshot_model_authority(
    authority: ModelInferenceProviderAuthorityDescriptor,
) -> ModelInferenceProviderAuthorityDescriptor:
    return ModelInferenceProviderAuthorityDescriptor(
        provider_id=authority.provider_id,
        provider_plugin_id=authority.provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )


def _snapshot_sidecar(sidecar: ProviderContractSidecarResult) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=sidecar.provider_id,
        provider_plugin_id=sidecar.provider_plugin_id,
        capability_name=sidecar.capability_name,
        activated_manifest_digest=sidecar.activated_manifest_digest,
        runtime_artifact_revision=sidecar.runtime_artifact_revision,
        steward_plugin_id=sidecar.steward_plugin_id,
        contract_id=sidecar.contract_id,
        contract_digest=sidecar.contract_digest,
    )


def _required_text(field_name: str, value: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise _unavailable()
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise _unavailable()
    return value


def _required_identifier(field_name: str, value: str) -> str:
    if type(value) is not str or IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise _unavailable()
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise _unavailable() from None
    if len(encoded) > _MAXIMUM_IDENTIFIER_UTF8_BYTES:
        raise _unavailable()
    return value


def _required_model_id(value: str) -> str:
    value = _required_text("model_id", value)
    if len(value.encode("utf-8")) > _MAXIMUM_MODEL_ID_UTF8_BYTES:
        raise _unavailable()
    return value


def _unavailable() -> _AgentRunMemoryAwareOuterPrebindingUnavailable:
    return _AgentRunMemoryAwareOuterPrebindingUnavailable(
        AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON
    )
