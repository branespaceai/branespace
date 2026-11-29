"""One inert proposal, using the exact package under review and public fixture data."""

from base64 import b64decode
from functools import cache
from hashlib import sha256

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_ID,
    ContextualModelInferenceToolsRequest,
    ContextualModelInferenceToolsRequestV2,
    ContextualModelInferenceToolsRequestV3,
    ContextualModelInferenceToolsRequestV4,
    ModelInferenceToolsRequest,
    ModelInferenceToolsResponse,
    ModelInferenceUnifiedToolsResponse,
    ModelToolProposal,
    ModelUnifiedToolProposal,
    unified_tool_definition_set_digest,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    parse_bounded_json,
    tool_value_digest,
)

_PACKAGES = {
    MODEL_INFER_TOOLS_CONTRACT_ID: (1, ModelInferenceToolsRequest),
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID: (1, ContextualModelInferenceToolsRequest),
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID: (2, ContextualModelInferenceToolsRequestV2),
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID: (3, ContextualModelInferenceToolsRequestV3),
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID: (4, ContextualModelInferenceToolsRequestV4),
}
_PROMPT = 'Call the supplied check function once with value "confirmed".'
_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aVxkAAAAASUVORK5CYII="
)
_FIXTURE = b64decode(_PNG, validate=True)


def model_check_request(contract_id, model_id):
    version, request_type = _PACKAGES[contract_id]
    if not isinstance(model_id, str) or "*" in model_id or model_id != model_id.strip():
        raise ValueError("exact model required")
    definition = AgentToolDefinition.create(
        tool_alias="tool_0001",
        public_name="Compatibility check",
        public_description="Returns the supplied check value.",
        arguments_schema=AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
                "additionalProperties": False,
            }
        ),
    )
    definitions = [definition.payload]
    binding = tool_value_digest("native_tool.compatibility.fixture.v1", {"purpose": "model tools"})
    blocks = [{"type": "text", "text": _PROMPT}]
    if contract_id == MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID:
        blocks.append(
            {
                "type": "artifact",
                "artifact_id": "00000000-0000-4000-8000-000000000001",
                "artifact_version_id": "00000000-0000-4000-8000-000000000002",
                "content_object_id": sha256(_FIXTURE).hexdigest(),
                "display_name": "check.png",
                "media_type": "image/png",
                "size_bytes": len(_FIXTURE),
                "encoding": "base64",
                "data": _PNG,
            }
        )
    return request_type(
        {
            "schema_version": version,
            "model": {"requested_model_id": model_id},
            "input": blocks,
            "generation": {"max_output_tokens": 128},
            "tool_definitions": definitions,
            "tool_definition_set_digest": (
                unified_tool_definition_set_digest(binding, binding, definitions)
                if version == 4
                else tool_definition_set_digest(binding, definitions)
            ),
            "tool_exchange": [],
            **({"instructions": _PROMPT} if version >= 3 else {}),
        }
    )


@cache
def model_check_template_digest(contract_id):
    template = dict(model_check_request(contract_id, "check-template").payload)
    del template["model"]
    return scoped_authority_scope_digest(template)


def confirms_model_check(contract_id, payload):
    response = (
        ModelInferenceUnifiedToolsResponse
        if contract_id == MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID
        else ModelInferenceToolsResponse
    )(payload).result
    if (
        not isinstance(response, (ModelToolProposal, ModelUnifiedToolProposal))
        or response.tool_alias != "tool_0001"
    ):
        return False
    try:
        return parse_bounded_json(response.arguments_json, maximum_bytes=256) == {
            "value": "confirmed"
        }
    except ValueError:
        return False
