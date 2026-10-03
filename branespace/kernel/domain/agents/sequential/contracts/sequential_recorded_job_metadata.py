"""Structural parser for immutable recorded sequential Job metadata.

Current admission validation intentionally binds a sequential profile to the
contract package and runtime requirement shipped by this Core release.  That
is the right rule for starting new work, but it is not a sound way to interpret
an older canonical Job fact: a later release must not turn an already-recorded
completed computer effect back into an unresolved effect merely because the
current release's binding constants differ.

This module therefore recognizes only the retained recorded schemas,
validates their complete content-free structure against the exact historical
kernel-contract whitelist, and recomputes the recorded binding digest from the
recorded bytes.  It does not make the result eligible for new dispatch; callers
must still use the strict current validator for admission.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    validate_agent_run_initiator_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    COMPUTER_POSIX_CONTRACT_ID,
    COMPUTER_WINDOWS_CONTRACT_ID,
    CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
    CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTRACT_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL,
    SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
    SEQUENTIAL_AGENT_RUN_CAPABILITY_NAME,
    SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID,
    SEQUENTIAL_COMPUTER_CAPABILITY_NAME,
    SEQUENTIAL_COMPUTER_EXECUTION_PROFILE,
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentSessionMetadataValidationError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.governance.agent_run_policy import (
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)

_BASE_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "capability_name",
        "host_generation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_contract_steward_plugin_id",
        "agent_contract_id",
        "agent_contract_digest",
        "agent_runtime_sidecar_steward_plugin_id",
        "agent_runtime_sidecar_contract_id",
        "agent_runtime_sidecar_contract_digest",
        "agent_worker_handler_facet_id",
        "agent_settings_revision",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "model_manifest_digest",
        "model_runtime_artifact_revision",
        "model_contract_steward_plugin_id",
        "model_contract_id",
        "model_contract_digest",
        "model_runtime_sidecar_steward_plugin_id",
        "model_runtime_sidecar_contract_id",
        "model_runtime_sidecar_contract_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "memory_mode",
        "memory_plugin_id",
        "memory_scope_id",
        "memory_scope_digest",
        "memory_recall_provider_id",
        "memory_recall_binding_digest",
        "memory_recall_authority_scope_digest",
        "memory_observe_provider_id",
        "memory_observe_binding_digest",
        "memory_observe_authority_scope_digest",
        "memory_recipient_id",
        "memory_downstream_flow_id",
        "memory_policy_id",
        "memory_limits_id",
        "memory_recall_dependency_id",
        "memory_observe_dependency_id",
        "computer_binding",
        "computer_output_flow_id",
        "runtime_requirement_digest",
    }
)
_TOOL_BINDING_FIELDS = frozenset({"image_generation_binding", "web_search_binding"})
_FUNCTION_TOOL_BINDING_FIELDS = frozenset(
    {"function_tool_bindings", "function_tool_binding_set_digest", "model_tools_authority_scope"}
)
_FUNCTION_TOOL_PROFILES = frozenset(
    {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    }
)
_JOB_METADATA_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "plan_commitment",
        "payload_persisted",
        "response_data_persisted",
    }
)
_MEMORY_FIELDS = (
    "memory_plugin_id",
    "memory_scope_id",
    "memory_scope_digest",
    "memory_recall_provider_id",
    "memory_recall_binding_digest",
    "memory_recall_authority_scope_digest",
    "memory_observe_provider_id",
    "memory_observe_binding_digest",
    "memory_observe_authority_scope_digest",
    "memory_recipient_id",
    "memory_downstream_flow_id",
    "memory_policy_id",
    "memory_limits_id",
    "memory_recall_dependency_id",
    "memory_observe_dependency_id",
)
_BINDING_DIGEST_FIELDS = frozenset(
    {
        "agent_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_contract_digest",
        "agent_runtime_sidecar_contract_digest",
        "model_manifest_digest",
        "model_runtime_artifact_revision",
        "model_contract_digest",
        "model_runtime_sidecar_contract_digest",
        "model_authority_scope_digest",
        "runtime_requirement_digest",
    }
)
_COMPUTER_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "profile_id",
        "capability_name",
        "host_generation_id",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "resource_reference",
        "provider_resource_id",
        "resource_descriptor_revision",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "platform_family",
        "principal_class",
        "principal_digest",
        "trust_class",
        "containment",
        "policy_digest",
        "limits_digest",
    }
)
_COMPUTER_DIGEST_FIELDS = frozenset(
    {
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_digest",
        "runtime_sidecar_contract_digest",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "principal_digest",
        "policy_digest",
        "limits_digest",
    }
)
_NATIVE_TOOL_BINDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "capability_name",
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)
_NATIVE_TOOL_DIGEST_FIELDS = frozenset(
    {
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_digest",
        "runtime_sidecar_contract_digest",
        "authority_scope_digest",
    }
)
_IMAGE_V1_TOOL_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2,
    }
)
_IMAGE_V2_TOOL_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        *_FUNCTION_TOOL_PROFILES,
    }
)
_TOOL_PROFILES = _IMAGE_V1_TOOL_PROFILES | _IMAGE_V2_TOOL_PROFILES
_RECORDED_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
        *_TOOL_PROFILES,
    }
)
# These values are an intentionally local historical whitelist.  Importing the
# current release's unsuffixed digest constants here would make an upgrade
# reinterpret an already-recorded Job.  Release and runtime-artifact revisions
# remain dynamic, content-addressed pins; only the kernel-owned contract package
# and its host-fixed runtime requirement are frozen per retained profile.
_RECORDED_PROFILE_PACKAGES = {
    UNIFIED_FUNCTION_TOOLS_PROFILE: (
        "sha256:a5d4528908c959b79323e39997bff8018e1eb19c5865e413a8855025d33fc7aa",
        "model.infer.contextual_tools.v4",
        "sha256:66c2c222f29dea6ffb045925d4c53b5ad84dfa0a21cc862ec9d0ac07385cd395",
        "sha256:58941905480dd893152c3176610302d037e1e0a2e10f0c8f38a743594c6d6ede",
    ),
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        "sha256:b0674ce7bc57e2819e693d73493199dd8db38030076a64c677e78e826975c7fc",
        "model.infer.contextual_tools.v3",
        "sha256:bc67f8a7cd97b373c82e499cbefd9c70ee39f04e65a74a031f0b2a16bad8687b",
        "sha256:971f8292c9d3595e99d8de169bac584e80a7f23a1c730db13114c2a24b72307b",
    ),
    FUNCTION_TOOLS_PROFILE: (
        "sha256:42d82807e8dec6946f7c96a89fde15ffd1a3251f959eb8d4b746cda820d896e5",
        "model.infer.tools.v1",
        "sha256:cf4eb3448dec1a4c23c96311733add8a2a9dc3a6394f871d246eb3f6e7c52556",
        "sha256:aed689d03bcc34d66a3ac94c1f6b1db6116d3c6b832403efd2af08828f194df4",
    ),
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: (
        "sha256:5998b02048cdac48d59957704f2f88b09f06fdd60e41e234fa397da8e0bc7ea2",
        "model.infer.contextual_tools.v2",
        "sha256:7e30ebd748ae99242ed60010f9b71297f12547e8250ebfa793c3bcd9e3912062",
        "sha256:2e06336710e7425770f4ed4106e8182be130600740fa80409095e150be6656ed",
    ),
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE: (
        "sha256:3aa34dc6ed515e7870efe775f7a64569aa8e96199725a40b498c86f964a090b6",
        "model.infer.contextual_tools.v1",
        "sha256:9c55a29be9de091c987d096ae9e27c4912dfbe85f786b15ba4bb1e25131f7abd",
        "sha256:50a7edd9caf7189693fd7ba3a952a49efd9ad2d4600fa5ded603c47011ee147a",
    ),
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6",
        MODEL_INFER_CONTRACT_ID,
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:5e8632ada70a37e51e0fcddaa35fa7674b4f329f25ad332163de9a3c8ed110f1",
    ),
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:b8880b2dc5ca8fd8638157dc7bab088c15cd0f673428f470394b7efb0e92a279",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:4a81fd84305c561437065f59453651c9a83c023a1941591e6ed14478a8bd7203",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:6ebd32c39dbda0ae9943390be4f1a8eadb2e388d0b9b11bb79582ac0e735bf33",
        MODEL_INFER_CONTRACT_ID,
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:c2324646c570dcb4cea19e631ae324ba22d90f31daecbdb2f97653c3a3a8a6e5",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:8a1f8ca6f222b8b10233c25408ea4e7c4bc21520392f46829a42cdcae9030e71",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:1b9e8cc7e877e3a13acc9820f45f4b83c95ebc9d436a7337d465cfe388166736",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
        "sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95",
        MODEL_INFER_CONTRACT_ID,
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:28331488af1fcbb0675d379f697efa8b25075f45728ab003a862aa5d6b0a2e31",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V2: (
        "sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:6ca4fc86d7c2ba9bd9b33985155b4888b6a270904b2c0ee34e3ebafaf0e3ee4c",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
        "sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8",
        MODEL_INFER_CONTRACT_ID,
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:72d94c3037a7db3b96c305af94cc047c4daf14c8c975c2037c108d80ddcdd97b",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V3: (
        "sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:83fc70377022c5059cb5e55bd9fec749a8d65e0acf961e60433bf6c5109d47e1",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:6678deddf8650658e2be8030a6a8eaae9812f374874b96f5930a3d6e084d02eb",
        MODEL_INFER_CONTRACT_ID,
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:847846539a54e38963f7c25f6dc45f3e82e0b4c7370136674aad5dc963471d15",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE_V4: (
        "sha256:de6d765cc45977e8eb5a8ef00baef8b9c4b8ba42115b94f00e152064d9b84afb",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:743d2d886c0c265eacb992486d22dcbcce87d2d42615aecf88128da8775e63b9",
    ),
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE: (
        "sha256:f2fbd06e444113f12bc998137a10a1236f95dcd9112c4ab84bf3826f32afc0d0",
        MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:b8a5c69456a603fe0feb854e8946a1dbef4c1e904a8081b19e32cd2cc34b8531",
    ),
}
_RECORDED_COMPUTER_CONTRACTS = {
    "posix": (
        COMPUTER_POSIX_CONTRACT_ID,
        "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c",
    ),
    "windows": (
        COMPUTER_WINDOWS_CONTRACT_ID,
        "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b",
    ),
}
_RECORDED_IMAGE_V1_CONTRACT_DIGEST = (
    "sha256:3d2a6587bc4aeb7fe3f65a79be3e21cc64f875a9282a9803f6aa04d3f67ecbbd"
)
_RECORDED_IMAGE_V2_CONTRACT_DIGEST = (
    "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
)
_RECORDED_WEB_SEARCH_CONTRACT_DIGEST = (
    "sha256:9e8298d087b08ca3f51e9a92ded965a5bdf2d4db119a26051c902740246a9f4f"
)
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"hmac-sha256:[0-9a-f]{64}", re.ASCII)
_MAX_TEXT_UTF8_BYTES = 255


def validate_recorded_sequential_agent_run_job_metadata(payload: Any) -> Mapping[str, Any]:
    """Parse retained recorded metadata without granting current eligibility."""

    exact = _json_object(payload, "recorded sequential agent Job metadata")
    remote = exact.get("schema_id") == REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID
    fields = _JOB_METADATA_FIELDS | ({"agent_run_policy"} if "agent_run_policy" in exact else set())
    _require_exact_fields(exact, fields, "recorded sequential agent Job metadata")
    if "agent_run_policy" in exact:
        try:
            agent_run_policy_snapshot_from_value(exact["agent_run_policy"])
        except ValueError as exc:
            raise SequentialAgentSessionMetadataValidationError(
                "recorded agent_run_policy is invalid."
            ) from exc
        if exact["execution_profile"] not in _FUNCTION_TOOL_PROFILES:
            raise SequentialAgentSessionMetadataValidationError(
                "recorded agent_run_policy profile is invalid."
            )
    _require_literal(
        "schema_id",
        exact["schema_id"],
        REMOTE_AGENT_RUN_JOB_METADATA_SCHEMA_ID
        if remote
        else SEQUENTIAL_AGENT_RUN_JOB_METADATA_SCHEMA_ID,
    )
    _require_version(exact["schema_version"])
    _require_uuid("invocation_id", exact["invocation_id"])
    _require_uuid("delegation_id", exact["delegation_id"])
    for field_name in ("agent_provider_id", "agent_provider_plugin_id"):
        _require_text(field_name, exact[field_name])
    profile = _require_recorded_profile(exact["execution_profile"])
    _require_literal(
        "authority_scope_schema_id",
        exact["authority_scope_schema_id"],
        REMOTE_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID
        if remote
        else SEQUENTIAL_AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    try:
        initiator = validate_agent_run_initiator_payload(exact["initiator"])
    except ValueError as exc:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded sequential agent Job initiator is invalid."
        ) from exc
    if initiator["kind"] != ("remote_channel" if remote else "local_operator"):
        raise SequentialAgentSessionMetadataValidationError(
            "recorded sequential agent Job initiator must be local operator."
        )
    binding = _validate_recorded_binding(exact["binding"], profile=profile)
    if remote and initiator["remote_channel"]["host_generation"] != binding["host_generation_id"]:
        raise SequentialAgentSessionMetadataValidationError("recorded remote generation differs.")
    expected_binding_digest = _recorded_binding_digest(binding)
    if exact["binding_digest"] != expected_binding_digest:
        raise SequentialAgentSessionMetadataValidationError(
            "binding_digest does not match the recorded Job binding."
        )
    if (
        exact["agent_provider_id"] != binding["agent_provider_id"]
        or exact["agent_provider_plugin_id"] != binding["agent_provider_plugin_id"]
        or profile != binding["execution_profile"]
    ):
        raise SequentialAgentSessionMetadataValidationError(
            "recorded Job agent provider does not match its binding."
        )
    for field_name in (
        "binding_digest",
        "authority_scope_digest",
        "delegation_scope_digest",
    ):
        _require_sha256(field_name, exact[field_name])
    _require_hmac_sha256("plan_commitment", exact["plan_commitment"])
    if exact["payload_persisted"] is not False or exact["response_data_persisted"] is not False:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded sequential agent lifecycle cannot persist content."
        )
    return freeze_json_like(exact)


def _validate_recorded_binding(payload: Any, *, profile: str) -> Mapping[str, Any]:
    exact = _json_object(payload, "recorded sequential agent binding")
    function_tools = profile in _FUNCTION_TOOL_PROFILES
    fields = (
        _BASE_BINDING_FIELDS | _TOOL_BINDING_FIELDS
        if profile in _TOOL_PROFILES
        else _BASE_BINDING_FIELDS
    )
    if function_tools:
        fields |= _FUNCTION_TOOL_BINDING_FIELDS
    _require_exact_fields(exact, fields, "recorded sequential agent binding")
    _require_literal(
        "schema_id",
        exact["schema_id"],
        "agent.run.sequential.binding.v2"
        if function_tools
        else SEQUENTIAL_AGENT_RUN_BINDING_SCHEMA_ID,
    )
    _require_version(exact["schema_version"], expected=2 if function_tools else 1)
    _require_literal("execution_profile", exact["execution_profile"], profile)
    _require_literal(
        "capability_name", exact["capability_name"], SEQUENTIAL_AGENT_RUN_CAPABILITY_NAME
    )
    _require_uuid("host_generation_id", exact["host_generation_id"])
    for field_name in (
        fields
        - _BINDING_DIGEST_FIELDS
        - {
            "schema_id",
            "schema_version",
            "execution_profile",
            "capability_name",
            "agent_settings_revision",
            "memory_mode",
            *_MEMORY_FIELDS,
            "computer_binding",
            "computer_output_flow_id",
            *_TOOL_BINDING_FIELDS,
            *_FUNCTION_TOOL_BINDING_FIELDS,
        }
    ):
        _require_text(field_name, exact[field_name])
    for field_name in _BINDING_DIGEST_FIELDS:
        _require_sha256(field_name, exact[field_name])
    _require_literal(
        "agent_worker_handler_facet_id",
        exact["agent_worker_handler_facet_id"],
        "agent.run.worker_handler.sequential.v2"
        if function_tools
        else AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    )
    (
        agent_contract_digest,
        model_contract_id,
        model_contract_digest,
        runtime_requirement_digest,
    ) = _RECORDED_PROFILE_PACKAGES[profile]
    _require_recorded_contract_pair(
        exact,
        prefix="agent",
        steward=AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=profile,
        digest=agent_contract_digest,
    )
    _require_recorded_contract_pair(
        exact,
        prefix="model",
        steward=CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=model_contract_id,
        digest=model_contract_digest,
    )
    model_scope_id = "model.infer.authority_scope.v1"
    if function_tools:
        model_scope_id = {
            FUNCTION_TOOLS_PROFILE: MODEL_TOOLS_SCOPE_ID,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
            UNIFIED_FUNCTION_TOOLS_PROFILE: UNIFIED_MODEL_TOOLS_SCOPE_ID,
        }[profile]
        _validate_recorded_function_tools(exact, model_scope_id=model_scope_id)
    _require_literal(
        "model_authority_scope_schema_id",
        exact["model_authority_scope_schema_id"],
        model_scope_id,
    )
    settings_revision = exact["agent_settings_revision"]
    if settings_revision is not None:
        _require_text("agent_settings_revision", settings_revision)
    if exact["agent_provider_plugin_id"] == exact["model_provider_plugin_id"]:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded agent and model providers must be owned by different plugins."
        )
    _validate_memory_fields(exact)
    if profile in _TOOL_PROFILES:
        _validate_recorded_native_tools(exact, profile=profile)
    computer = _validate_recorded_computer_binding(exact["computer_binding"])
    if computer["host_generation_id"] != exact["host_generation_id"]:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded agent and computer binding generations differ."
        )
    _require_literal(
        "computer_output_flow_id",
        exact["computer_output_flow_id"],
        SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    )
    _require_literal(
        "runtime_requirement_digest",
        exact["runtime_requirement_digest"],
        runtime_requirement_digest,
    )
    return freeze_json_like(exact)


def _validate_recorded_function_tools(exact: Mapping[str, Any], *, model_scope_id: str) -> None:
    try:
        bindings = SavedToolBindingSet(
            tuple(SavedToolBinding(item) for item in exact["function_tool_bindings"])
        )
        scope = ModelToolsAuthorityScope(model_scope_id, exact["model_tools_authority_scope"])
        scope.require_binding_set(bindings)
    except (ValueError, TypeError) as exc:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded function tool binding is invalid."
        ) from exc
    if (
        bindings.digest != exact["function_tool_binding_set_digest"]
        or scope.digest != exact["model_authority_scope_digest"]
        or any(
            scope.payload[group][field] != exact[binding_field]
            for group, field, binding_field in (
                ("provider", "provider_id", "model_provider_id"),
                ("provider", "provider_plugin_id", "model_provider_plugin_id"),
                ("model", "model_id", "model_id"),
            )
        )
    ):
        raise SequentialAgentSessionMetadataValidationError(
            "recorded function tool model scope is inconsistent."
        )


def _validate_memory_fields(exact: Mapping[str, Any]) -> None:
    mode = exact["memory_mode"]
    if mode == "disabled":
        if any(exact[field_name] is not None for field_name in _MEMORY_FIELDS):
            raise SequentialAgentSessionMetadataValidationError(
                "recorded disabled Memory binding fields must all be null."
            )
        return
    if mode != "bound":
        raise SequentialAgentSessionMetadataValidationError("recorded memory_mode is unsupported.")
    for field_name in _MEMORY_FIELDS:
        if field_name.endswith("_digest"):
            _require_sha256(field_name, exact[field_name])
        else:
            _require_text(field_name, exact[field_name])
    for field_name, expected in (
        ("memory_recipient_id", "agent.memory_recipient.sequential_agent.v1"),
        ("memory_downstream_flow_id", "agent.memory_downstream_flow.sequential_bound_model.v1"),
        ("memory_policy_id", "agent.memory_policy.persistence_admitted.v1"),
        ("memory_limits_id", "agent.memory_limits.bounded.v1"),
        ("memory_recall_dependency_id", "agent.memory_dependency.recall.v1"),
        ("memory_observe_dependency_id", "agent.memory_dependency.observe.v1"),
    ):
        _require_literal(field_name, exact[field_name], expected)


def _validate_recorded_computer_binding(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "recorded sequential computer binding")
    _require_exact_fields(exact, _COMPUTER_BINDING_FIELDS, "recorded sequential computer binding")
    _require_literal("schema_id", exact["schema_id"], SEQUENTIAL_COMPUTER_BINDING_SCHEMA_ID)
    _require_version(exact["schema_version"])
    _require_literal("profile_id", exact["profile_id"], SEQUENTIAL_COMPUTER_EXECUTION_PROFILE)
    _require_literal(
        "capability_name", exact["capability_name"], SEQUENTIAL_COMPUTER_CAPABILITY_NAME
    )
    _require_uuid("host_generation_id", exact["host_generation_id"])
    _require_uuid("resource_reference", exact["resource_reference"])
    for field_name in (
        _COMPUTER_BINDING_FIELDS
        - _COMPUTER_DIGEST_FIELDS
        - {
            "schema_id",
            "schema_version",
            "profile_id",
            "capability_name",
            "platform_family",
            "principal_class",
            "trust_class",
            "containment",
        }
    ):
        _require_text(field_name, exact[field_name])
    for field_name in _COMPUTER_DIGEST_FIELDS:
        _require_sha256(field_name, exact[field_name])
    try:
        contract_id, contract_digest = _RECORDED_COMPUTER_CONTRACTS[exact["platform_family"]]
    except (KeyError, TypeError) as exc:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded computer platform_family is unsupported."
        ) from exc
    _require_literal("principal_class", exact["principal_class"], "current_user")
    _require_literal("trust_class", exact["trust_class"], "trusted_host")
    _require_literal("containment", exact["containment"], "none")
    _require_recorded_contract_pair(
        exact,
        prefix="computer",
        steward=CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        digest=contract_digest,
    )
    return freeze_json_like(exact)


def _validate_recorded_native_tools(exact: Mapping[str, Any], *, profile: str) -> None:
    image_schema = (
        SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID_V1
        if profile in _IMAGE_V1_TOOL_PROFILES
        else SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
    )
    for (
        field_name,
        schema_id,
        schema_version,
        capability_name,
        contract_id,
        contract_digest,
        authority_schema,
    ) in (
        (
            "image_generation_binding",
            image_schema,
            1 if profile in _IMAGE_V1_TOOL_PROFILES else 2,
            "image.generate",
            "image.generate.v1" if profile in _IMAGE_V1_TOOL_PROFILES else "image.generate.v2",
            _RECORDED_IMAGE_V1_CONTRACT_DIGEST
            if profile in _IMAGE_V1_TOOL_PROFILES
            else _RECORDED_IMAGE_V2_CONTRACT_DIGEST,
            "image.generate.authority_scope.v1"
            if profile in _IMAGE_V1_TOOL_PROFILES
            else "image.generate.authority_scope.v2",
        ),
        (
            "web_search_binding",
            SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
            1,
            "web.search",
            "web.search.v1",
            _RECORDED_WEB_SEARCH_CONTRACT_DIGEST,
            "web.search.authority_scope.v1",
        ),
    ):
        value = exact[field_name]
        if value is None:
            continue
        binding = _json_object(value, f"recorded {field_name}")
        _require_exact_fields(binding, _NATIVE_TOOL_BINDING_FIELDS, f"recorded {field_name}")
        _require_literal("schema_id", binding["schema_id"], schema_id)
        if (
            type(binding["schema_version"]) is not int
            or binding["schema_version"] != schema_version
        ):
            raise SequentialAgentSessionMetadataValidationError(
                f"recorded {field_name} schema_version is invalid."
            )
        _require_literal("capability_name", binding["capability_name"], capability_name)
        for native_field in (
            _NATIVE_TOOL_BINDING_FIELDS
            - _NATIVE_TOOL_DIGEST_FIELDS
            - {"schema_id", "schema_version", "connection_type_id"}
        ):
            _require_text(native_field, binding[native_field])
        for native_field in _NATIVE_TOOL_DIGEST_FIELDS:
            _require_sha256(native_field, binding[native_field])
        if binding["connection_type_id"] is not None:
            _require_text("connection_type_id", binding["connection_type_id"])
        _require_recorded_contract_pair(
            binding,
            prefix="native_tool",
            steward="ai.branespace.core.tools",
            contract_id=contract_id,
            digest=contract_digest,
        )
        _require_literal(
            "authority_scope_schema_id",
            binding["authority_scope_schema_id"],
            authority_schema,
        )


def _require_recorded_contract_pair(
    payload: Mapping[str, Any],
    *,
    prefix: str,
    steward: str,
    contract_id: str,
    digest: str,
) -> None:
    if prefix == "agent":
        primary_steward = "agent_contract_steward_plugin_id"
        primary_id = "agent_contract_id"
        primary_digest = "agent_contract_digest"
        sidecar_steward = "agent_runtime_sidecar_steward_plugin_id"
        sidecar_id = "agent_runtime_sidecar_contract_id"
        sidecar_digest = "agent_runtime_sidecar_contract_digest"
    elif prefix == "model":
        primary_steward = "model_contract_steward_plugin_id"
        primary_id = "model_contract_id"
        primary_digest = "model_contract_digest"
        sidecar_steward = "model_runtime_sidecar_steward_plugin_id"
        sidecar_id = "model_runtime_sidecar_contract_id"
        sidecar_digest = "model_runtime_sidecar_contract_digest"
    elif prefix == "computer":
        primary_steward = "contract_steward_plugin_id"
        primary_id = "contract_id"
        primary_digest = "contract_digest"
        sidecar_steward = "runtime_sidecar_steward_plugin_id"
        sidecar_id = "runtime_sidecar_contract_id"
        sidecar_digest = "runtime_sidecar_contract_digest"
    else:
        primary_steward = "contract_steward_plugin_id"
        primary_id = "contract_id"
        primary_digest = "contract_digest"
        sidecar_steward = "runtime_sidecar_steward_plugin_id"
        sidecar_id = "runtime_sidecar_contract_id"
        sidecar_digest = "runtime_sidecar_contract_digest"
    _require_literal(primary_steward, payload[primary_steward], steward)
    _require_literal(sidecar_steward, payload[sidecar_steward], steward)
    _require_literal(primary_id, payload[primary_id], contract_id)
    _require_literal(sidecar_id, payload[sidecar_id], contract_id)
    _require_literal(primary_digest, payload[primary_digest], digest)
    _require_literal(sidecar_digest, payload[sidecar_digest], digest)


def _recorded_binding_digest(binding: Mapping[str, Any]) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": (
            "agent.run.sequential.binding_digest.v2"
            if binding["schema_version"] == 2
            else SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL
        ),
        "binding": binding,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _require_recorded_profile(value: Any) -> str:
    if type(value) is not str or value not in _RECORDED_PROFILES:
        raise SequentialAgentSessionMetadataValidationError(
            "recorded execution_profile is unsupported."
        )
    return value


def _json_object(value: Any, label: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SequentialAgentSessionMetadataValidationError(
            f"{label} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise SequentialAgentSessionMetadataValidationError(f"{label} must be an object.")
    return compatible


def _require_exact_fields(value: Mapping[str, Any], fields: frozenset[str], label: str) -> None:
    if set(value) != fields:
        raise SequentialAgentSessionMetadataValidationError(f"{label} fields are not exact.")


def _require_literal(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise SequentialAgentSessionMetadataValidationError(f"recorded {field_name} is invalid.")


def _require_version(value: Any, *, expected: int = 1) -> None:
    if type(value) is not int or value != expected:
        raise SequentialAgentSessionMetadataValidationError("recorded schema_version is invalid.")


def _require_text(field_name: str, value: Any) -> None:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise SequentialAgentSessionMetadataValidationError(f"recorded {field_name} is invalid.")


def _require_sha256(field_name: str, value: Any) -> None:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"recorded {field_name} must be a canonical SHA-256 digest."
        )


def _require_hmac_sha256(field_name: str, value: Any) -> None:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialAgentSessionMetadataValidationError(
            f"recorded {field_name} must be a canonical HMAC-SHA-256 commitment."
        )


def _require_uuid(field_name: str, value: Any) -> None:
    if type(value) is not str:
        raise SequentialAgentSessionMetadataValidationError(
            f"recorded {field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialAgentSessionMetadataValidationError(
            f"recorded {field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialAgentSessionMetadataValidationError(
            f"recorded {field_name} must be a canonical RFC 4122 UUID."
        )


__all__ = ("validate_recorded_sequential_agent_run_job_metadata",)
