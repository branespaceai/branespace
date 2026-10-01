"""Preseal exact optional native-tool roles for one sequential Run."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.agents.tools import (
    ResolvedAgentToolProviderOption,
    resolve_agent_tool_provider_option,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialNativeTool:
    binding: SequentialNativeToolBinding
    authority_scope: ImageGenerationAuthorityScope | WebSearchAuthorityScope
    resolved: ResolvedAgentToolProviderOption = field(repr=False, compare=False)


class NativeToolCompatibilityReviewRequired(RuntimeError):
    """An exact saved tool choice lacks current observed compatibility."""


def prepare_sequential_native_tool(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    capability_name: str,
    provider_id: str,
    provider_plugin_id: str,
    model_id: str,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> PreparedSequentialNativeTool | None:
    resolved = resolve_agent_tool_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        capability_name=capability_name,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        model_id=model_id,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
        _include_unverified=True,
    )
    if resolved is None:
        return None
    if resolved.option.availability == "unverified":
        raise NativeToolCompatibilityReviewRequired("native_tool_compatibility_review_required")
    authority_type: type[ImageGenerationAuthorityScope] | type[WebSearchAuthorityScope]
    if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
        authority_type = ImageGenerationAuthorityScope
        schema_id = SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
        schema_version = 2
    elif capability_name == WEB_SEARCH_CAPABILITY_NAME:
        authority_type = WebSearchAuthorityScope
        schema_id = SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID
        schema_version = 1
    else:
        return None
    authority = authority_type.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=resolved.authority.provider_class,
        model_id=model_id,
        data_egress_class=resolved.authority.data_egress_class,
        connection_type_id=resolved.authority.connection_type_id,
    )
    contract = resolved.contract
    binding = SequentialNativeToolBinding(
        {
            "schema_id": schema_id,
            "schema_version": schema_version,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": provider_plugin_id,
            "model_id": model_id,
            "activated_manifest_digest": resolved.activation.manifest_digest,
            "runtime_artifact_revision": resolved.activation.runtime_artifact_revision,
            "contract_steward_plugin_id": contract.steward_plugin_id,
            "contract_id": contract.contract_id,
            "contract_digest": contract.contract_digest,
            "runtime_sidecar_steward_plugin_id": contract.steward_plugin_id,
            "runtime_sidecar_contract_id": contract.contract_id,
            "runtime_sidecar_contract_digest": contract.contract_digest,
            "provider_class": resolved.authority.provider_class,
            "data_egress_class": resolved.authority.data_egress_class,
            "connection_type_id": resolved.authority.connection_type_id,
            "authority_scope_schema_id": authority.schema_id,
            "authority_scope_digest": authority.digest,
        }
    )
    return PreparedSequentialNativeTool(
        binding=binding,
        authority_scope=authority,
        resolved=resolved,
    )


__all__ = (
    "NativeToolCompatibilityReviewRequired",
    "PreparedSequentialNativeTool",
    "prepare_sequential_native_tool",
)
