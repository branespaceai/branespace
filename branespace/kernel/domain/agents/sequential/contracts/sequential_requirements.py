"""Host-fixed runtime requirement for the trusted-host sequential agent profile."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, final

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.contextual_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_contextual_trusted_host.v1"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2 = (
    "agent.run.sequential.conversation_tools_trusted_host.v2"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3 = (
    "agent.run.sequential.conversation_tools_trusted_host.v3"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_tools_trusted_host.v4"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4 = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
)
AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    )
)
AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    )
)
# Current admission surfaces use the historical public name. Recorded v1-v3
# metadata is interpreted only through the dedicated retained-lineage parser.
AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES = AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES
AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES = frozenset(
    (
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    )
)
# Contract parsing and explicit worker contribution do not publish a live profile.
# Public admission keeps the existing live set until the complete v2 path is enabled.
AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES = (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
)
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID = "agent.run.sequential.runtime_requirement.v1"
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL = (
    "agent.run.sequential.runtime_requirement_digest.v1"
)
AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID = "agent.run.worker_handler.sequential.v1"
AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID = "agent.run.worker_handler.sequential.v2"
AGENT_RUN_OPTIONAL_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST = (
    "sha256:5998b02048cdac48d59957704f2f88b09f06fdd60e41e234fa397da8e0bc7ea2"
)
AGENT_RUN_INSTRUCTION_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST = (
    "sha256:b0674ce7bc57e2819e693d73493199dd8db38030076a64c677e78e826975c7fc"
)
AGENT_RUN_UNIFIED_FUNCTION_TOOLS_CONTRACT_DIGEST = (
    "sha256:a5d4528908c959b79323e39997bff8018e1eb19c5865e413a8855025d33fc7aa"
)
AGENT_RUN_FUNCTION_TOOLS_CONTRACT_DIGEST = (
    "sha256:42d82807e8dec6946f7c96a89fde15ffd1a3251f959eb8d4b746cda820d896e5"
)
AGENT_RUN_CONTEXTUAL_FUNCTION_TOOLS_CONTRACT_DIGEST = (
    "sha256:3aa34dc6ed515e7870efe775f7a64569aa8e96199725a40b498c86f964a090b6"
)
AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"
AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST = (
    "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6"
)
AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST = (
    "sha256:b8880b2dc5ca8fd8638157dc7bab088c15cd0f673428f470394b7efb0e92a279"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTRACT_DIGEST = (
    "sha256:6ebd32c39dbda0ae9943390be4f1a8eadb2e388d0b9b11bb79582ac0e735bf33"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_CONTRACT_DIGEST = (
    "sha256:8a1f8ca6f222b8b10233c25408ea4e7c4bc21520392f46829a42cdcae9030e71"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_V2_CONTRACT_DIGEST = (
    "sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST = (
    "sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_V3_CONTRACT_DIGEST = (
    "sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST = (
    "sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST = (
    "sha256:6678deddf8650658e2be8030a6a8eaae9812f374874b96f5930a3d6e084d02eb"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_DIGEST = (
    "sha256:f2fbd06e444113f12bc998137a10a1236f95dcd9112c4ab84bf3826f32afc0d0"
)
AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST = (
    "sha256:de6d765cc45977e8eb5a8ef00baef8b9c4b8ba42115b94f00e152064d9b84afb"
)

AGENT_RUN_SEQUENTIAL_MODEL_ROLE = "agent.run.model_provider"
AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_ROLE = "agent.run.memory_recall_provider"
AGENT_RUN_SEQUENTIAL_MEMORY_OBSERVE_ROLE = "agent.run.memory_observe_provider"
AGENT_RUN_SEQUENTIAL_COMPUTER_ROLE = "agent.run.computer_resource"
AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_ROLE = "agent.run.image_generation_provider"
AGENT_RUN_SEQUENTIAL_WEB_SEARCH_ROLE = "agent.run.web_search_provider"

CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
MODEL_INFER_CONTEXTUAL_CONTRACT_ID = "model.infer.contextual.v1"
MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST = (
    "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397"
)
CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_RECALL_CONTRACT_ID = "memory.recall.v1"
MEMORY_RECALL_CONTRACT_DIGEST = (
    "sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9"
)
MEMORY_OBSERVE_CONTRACT_ID = "memory.observe.v1"
MEMORY_OBSERVE_CONTRACT_DIGEST = (
    "sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5"
)
CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"
COMPUTER_POSIX_CONTRACT_ID = "computer.execute.trusted_host.posix_argv.v1"
COMPUTER_POSIX_CONTRACT_DIGEST = (
    "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c"
)
COMPUTER_WINDOWS_CONTRACT_ID = "computer.execute.trusted_host.windows_create_process.v1"
COMPUTER_WINDOWS_CONTRACT_DIGEST = (
    "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b"
)
CORE_TOOLS_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
IMAGE_GENERATE_V1_CONTRACT_ID = "image.generate.v1"
IMAGE_GENERATE_V1_CONTRACT_DIGEST = (
    "sha256:3d2a6587bc4aeb7fe3f65a79be3e21cc64f875a9282a9803f6aa04d3f67ecbbd"
)
IMAGE_GENERATE_CONTRACT_ID = "image.generate.v2"
IMAGE_GENERATE_CONTRACT_DIGEST = (
    "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
)
WEB_SEARCH_CONTRACT_ID = "web.search.v1"
WEB_SEARCH_CONTRACT_DIGEST = (
    "sha256:9e8298d087b08ca3f51e9a92ded965a5bdf2d4db119a26051c902740246a9f4f"
)


class AgentRunSequentialRequirementValidationError(ValueError):
    """Raised when the host-fixed sequential requirement is not exact."""


def agent_run_sequential_execution_profile_is_contextual(execution_profile: str) -> bool:
    if execution_profile not in (
        AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
        | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent execution profile is unsupported."
        )
    return execution_profile in {
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }


def agent_run_sequential_execution_profile_supports_native_tools(
    execution_profile: str,
) -> bool:
    if execution_profile not in (
        AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
        | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent execution profile is unsupported."
        )
    return execution_profile in {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }


def agent_run_sequential_contract_digest(execution_profile: str) -> str:
    try:
        return {
            FUNCTION_TOOLS_PROFILE: AGENT_RUN_FUNCTION_TOOLS_CONTRACT_DIGEST,
            UNIFIED_FUNCTION_TOOLS_PROFILE: AGENT_RUN_UNIFIED_FUNCTION_TOOLS_CONTRACT_DIGEST,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                AGENT_RUN_OPTIONAL_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST
            ),
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                AGENT_RUN_INSTRUCTION_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST
            ),
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: AGENT_RUN_CONTEXTUAL_FUNCTION_TOOLS_CONTRACT_DIGEST,
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_V2_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_V3_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST
            ),
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_DIGEST
            ),
        }[execution_profile]
    except KeyError as exc:
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent execution profile is unsupported."
        ) from exc


def _runtime_requirement_value(execution_profile: str) -> dict[str, Any]:
    if agent_run_sequential_execution_profile_is_contextual(execution_profile):
        model_contract_id = MODEL_INFER_CONTEXTUAL_CONTRACT_ID
        model_contract_digest = MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST
    else:
        model_contract_id = MODEL_INFER_CONTRACT_ID
        model_contract_digest = MODEL_INFER_CONTRACT_DIGEST
    function_tools = execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    if function_tools:
        model_contract_id, model_contract_digest = {
            FUNCTION_TOOLS_PROFILE: (
                MODEL_INFER_TOOLS_CONTRACT_ID,
                MODEL_INFER_TOOLS_CONTRACT_DIGEST,
            ),
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: (
                MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
                MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
            ),
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
                MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
            ),
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
                MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
                MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
            ),
            UNIFIED_FUNCTION_TOOLS_PROFILE: (
                MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
                MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
            ),
        }[execution_profile]
    requirement = {
        "schema_id": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID,
        "schema_version": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
        "execution_profile": execution_profile,
        "model_role": AGENT_RUN_SEQUENTIAL_MODEL_ROLE,
        "model_contract_steward": CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
        "model_contract_id": model_contract_id,
        "model_contract_digest": model_contract_digest,
        "model_minimum_participants": 1,
        "model_maximum_participants": 1,
        "memory_recall_role": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_ROLE,
        "memory_recall_contract_steward": CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID,
        "memory_recall_contract_id": MEMORY_RECALL_CONTRACT_ID,
        "memory_recall_contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
        "memory_recall_minimum_participants": 0,
        "memory_recall_maximum_participants": 1,
        "memory_observe_role": AGENT_RUN_SEQUENTIAL_MEMORY_OBSERVE_ROLE,
        "memory_observe_contract_steward": CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID,
        "memory_observe_contract_id": MEMORY_OBSERVE_CONTRACT_ID,
        "memory_observe_contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        "memory_observe_minimum_participants": 0,
        "memory_observe_maximum_participants": 1,
        "memory_modes": ["disabled", "bound"],
        "memory_participant_correlation": "disabled_zero_or_bound_exact_pair",
        "computer_role": AGENT_RUN_SEQUENTIAL_COMPUTER_ROLE,
        "computer_contract_steward": CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
        "accepted_computer_contracts": [
            {
                "contract_ordinal": 1,
                "platform_family": "posix",
                "contract_steward_plugin_id": (CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID),
                "contract_id": COMPUTER_POSIX_CONTRACT_ID,
                "contract_digest": COMPUTER_POSIX_CONTRACT_DIGEST,
            },
            {
                "contract_ordinal": 2,
                "platform_family": "windows",
                "contract_steward_plugin_id": (CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID),
                "contract_id": COMPUTER_WINDOWS_CONTRACT_ID,
                "contract_digest": COMPUTER_WINDOWS_CONTRACT_DIGEST,
            },
        ],
        "computer_minimum_participants": 1,
        "computer_maximum_participants": 1,
        "sequential_callbacks": True,
        "maximum_active_callbacks": 1,
        "restart_resumption": "forbidden",
        "provider_selected_routing": "forbidden",
        "child_agents": "forbidden",
        "worker_handler_facet_id": AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    }
    if agent_run_sequential_execution_profile_supports_native_tools(execution_profile):
        legacy_image_contract = execution_profile in {
            AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
            AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        }
        image_contract_id = (
            IMAGE_GENERATE_V1_CONTRACT_ID if legacy_image_contract else IMAGE_GENERATE_CONTRACT_ID
        )
        image_contract_digest = (
            IMAGE_GENERATE_V1_CONTRACT_DIGEST
            if legacy_image_contract
            else IMAGE_GENERATE_CONTRACT_DIGEST
        )
        requirement.update(
            {
                "image_generation_role": AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_ROLE,
                "image_generation_contract_steward": (CORE_TOOLS_CONTRACT_STEWARD_PLUGIN_ID),
                "image_generation_contract_id": image_contract_id,
                "image_generation_contract_digest": image_contract_digest,
                "image_generation_minimum_participants": 0,
                "image_generation_maximum_participants": 1,
                "web_search_role": AGENT_RUN_SEQUENTIAL_WEB_SEARCH_ROLE,
                "web_search_contract_steward": CORE_TOOLS_CONTRACT_STEWARD_PLUGIN_ID,
                "web_search_contract_id": WEB_SEARCH_CONTRACT_ID,
                "web_search_contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
                "web_search_minimum_participants": 0,
                "web_search_maximum_participants": 1,
                "tool_provider_selected_routing": "forbidden",
            }
        )
    if function_tools:
        requirement.update(
            schema_id="agent.run.sequential.runtime_requirement.v2",
            schema_version=2,
            worker_handler_facet_id=AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID,
            provider_context_schema_id="agent.run.sequential.provider_context.v2",
            tool_leaf_consumer_requirement_schema_id="agent.run.tool_leaf_consumer_requirement.v1",
            tool_leaf_consumer_mode="finite_run_bound",
            function_tool_minimum_participants=1,
            function_tool_maximum_participants=32,
        )
    return requirement


_HOST_FIXED_RUNTIME_REQUIREMENTS = {
    profile: _runtime_requirement_value(profile)
    for profile in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES
}


def validate_agent_run_sequential_runtime_requirement_payload(
    payload: Any,
) -> Mapping[str, Any]:
    try:
        compatible = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement must be an object."
        )
    execution_profile = compatible.get("execution_profile")
    if compatible != _HOST_FIXED_RUNTIME_REQUIREMENTS.get(execution_profile):
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement does not match the host-fixed profile."
        )
    return freeze_json_like(compatible)


def agent_run_sequential_runtime_requirement_digest(payload: Any) -> str:
    requirement = validate_agent_run_sequential_runtime_requirement_payload(payload)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": (
            "agent.run.sequential.runtime_requirement_digest.v2"
            if requirement["schema_version"] == 2
            else AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL
        ),
        "runtime_requirement": requirement,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


@final
class AgentRunSequentialRuntimeRequirementDescriptor:
    """One provider association with the immutable host-authored requirement."""

    __slots__ = (
        "_digest",
        "_execution_profile",
        "_payload",
        "_provider_id",
        "_provider_plugin_id",
    )

    def __init__(
        self,
        *,
        provider_id: str,
        provider_plugin_id: str,
        execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    ) -> None:
        self._provider_id = _require_non_empty("provider_id", provider_id)
        self._provider_plugin_id = _require_non_empty("provider_plugin_id", provider_plugin_id)
        if execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise AgentRunSequentialRequirementValidationError(
                "sequential agent execution profile is unsupported."
            )
        self._execution_profile = execution_profile
        self._payload = validate_agent_run_sequential_runtime_requirement_payload(
            _HOST_FIXED_RUNTIME_REQUIREMENTS[execution_profile]
        )
        self._digest = agent_run_sequential_runtime_requirement_digest(self._payload)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self._provider_plugin_id

    @property
    def execution_profile(self) -> str:
        return self._execution_profile

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is AgentRunSequentialRuntimeRequirementDescriptor
            and self.provider_id == other.provider_id
            and self.provider_plugin_id == other.provider_plugin_id
            and self.execution_profile == other.execution_profile
            and self.payload == other.payload
            and self.digest == other.digest
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.provider_id,
                self.provider_plugin_id,
                self.execution_profile,
                self.digest,
            )
        )


def _require_non_empty(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise AgentRunSequentialRequirementValidationError(
            f"{field_name} must be a non-empty string."
        )
    return value
