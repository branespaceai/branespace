from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
)

_DIGEST_1 = "sha256:" + ("a" * 64)
_DIGEST_2 = "sha256:" + ("b" * 64)


def _tool_binding() -> SequentialAgentRunBinding:
    profile = AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
    payload = dict(_binding().payload)
    contract_digest = agent_run_sequential_contract_digest(profile)
    payload.update(
        {
            "execution_profile": profile,
            "agent_contract_id": profile,
            "agent_contract_digest": contract_digest,
            "agent_runtime_sidecar_contract_id": profile,
            "agent_runtime_sidecar_contract_digest": contract_digest,
            "image_generation_binding": _native_binding(IMAGE_GENERATE_CAPABILITY_NAME).payload,
            "web_search_binding": _native_binding(WEB_SEARCH_CAPABILITY_NAME).payload,
            "runtime_requirement_digest": AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=payload["agent_provider_id"],
                provider_plugin_id=payload["agent_provider_plugin_id"],
                execution_profile=profile,
            ).digest,
        }
    )
    return SequentialAgentRunBinding(payload)


def _native_binding(capability_name: str) -> SequentialNativeToolBinding:
    image = capability_name == IMAGE_GENERATE_CAPABILITY_NAME
    provider_id = "provider.image" if image else "provider.web"
    steward = (
        IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        if image
        else WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID
    )
    contract_id = IMAGE_GENERATE_CONTRACT_ID if image else WEB_SEARCH_CONTRACT_ID
    contract_digest = IMAGE_GENERATE_CONTRACT_DIGEST if image else WEB_SEARCH_CONTRACT_DIGEST
    authority = (
        ImageGenerationAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id="plugin.tools",
            provider_class="cloud_api",
            model_id="tool-model",
            data_egress_class="external_provider",
            connection_type_id="test.connection",
        )
        if image
        else WebSearchAuthorityScope.from_parts(
            provider_id=provider_id,
            provider_plugin_id="plugin.tools",
            provider_class="cloud_api",
            model_id="tool-model",
            data_egress_class="external_provider",
            connection_type_id="test.connection",
        )
    )
    return SequentialNativeToolBinding(
        {
            "schema_id": (
                SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
                if image
                else SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID
            ),
            "schema_version": 2 if image else 1,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": "plugin.tools",
            "model_id": "tool-model",
            "activated_manifest_digest": _DIGEST_1,
            "runtime_artifact_revision": _DIGEST_2,
            "contract_steward_plugin_id": steward,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
            "runtime_sidecar_steward_plugin_id": steward,
            "runtime_sidecar_contract_id": contract_id,
            "runtime_sidecar_contract_digest": contract_digest,
            "provider_class": "cloud_api",
            "data_egress_class": "external_provider",
            "connection_type_id": "test.connection",
            "authority_scope_schema_id": authority.schema_id,
            "authority_scope_digest": authority.digest,
        }
    )


if __name__ == "__main__":
    unittest.main()
