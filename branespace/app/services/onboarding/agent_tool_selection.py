"""Provider-neutral optional tool selection for the standard Agent preset."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.tools import (
    list_available_agent_tool_provider_options,
    resolve_agent_tool_provider_option,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.substrate.secrets import SecretVault


class StandardAgentToolSelectionAmbiguous(RuntimeError):
    """Raised when automatic selection cannot prove one exact tool route."""


def resolve_standard_agent_tool_selections(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    model_provider_plugin_id: str,
    model_id: str,
    vault: SecretVault | None = None,
) -> dict[str, str | None]:
    selections: dict[str, str | None] = {
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }
    for prefix, capability_name in (
        ("image_generation", IMAGE_GENERATE_CAPABILITY_NAME),
        ("web_search", WEB_SEARCH_CAPABILITY_NAME),
    ):
        authorities = tuple(
            sorted(
                (
                    authority
                    for authority in mounted_runtime.loading_result.agent_tool_authorities
                    if type(authority) is AgentToolProviderAuthorityDescriptor
                    and authority.capability_name == capability_name
                ),
                key=lambda authority: (
                    authority.provider_plugin_id,
                    authority.provider_id,
                ),
            )
        )
        provider_owned_available = tuple(
            authority
            for authority in authorities
            if authority.provider_plugin_id == model_provider_plugin_id
            and resolve_agent_tool_provider_option(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                capability_name=capability_name,
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                model_id=model_id,
                vault=vault,
            )
            is not None
        )
        if len(provider_owned_available) > 1:
            raise StandardAgentToolSelectionAmbiguous(
                f"standard {capability_name} provider selection is ambiguous."
            )
        if provider_owned_available:
            selected = provider_owned_available[0]
            selections[f"{prefix}_provider_id"] = selected.provider_id
            selections[f"{prefix}_provider_plugin_id"] = selected.provider_plugin_id
            selections[f"{prefix}_model_id"] = model_id
            continue

        independent_available = tuple(
            (authority, option)
            for authority in authorities
            if authority.provider_plugin_id != model_provider_plugin_id
            for option in list_available_agent_tool_provider_options(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                capability_name=capability_name,
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                vault=vault,
            )
        )
        if len(independent_available) > 1:
            raise StandardAgentToolSelectionAmbiguous(
                f"standard {capability_name} provider selection is ambiguous."
            )
        if independent_available:
            selected, option = independent_available[0]
            selections[f"{prefix}_provider_id"] = selected.provider_id
            selections[f"{prefix}_provider_plugin_id"] = selected.provider_plugin_id
            selections[f"{prefix}_model_id"] = option.option.model_id
    return selections


__all__ = [
    "StandardAgentToolSelectionAmbiguous",
    "resolve_standard_agent_tool_selections",
]
