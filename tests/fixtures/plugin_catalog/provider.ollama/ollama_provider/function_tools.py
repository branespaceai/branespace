"""Stateless Ollama chat translation for closed function-tool packages."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from branespace.plugin_api.contracts.agent_tools_v1 import MAX_ARGUMENT_BYTES
from branespace.plugin_api.contracts.model_infer_tools_v1 import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_STEWARD_PLUGIN_ID,
    AgentToolContractValidationError,
    ContextualModelInferenceToolsRequestV3,
    ModelInferenceToolsResponse,
    validate_model_infer_tools_request_payload,
)
from branespace.plugin_api.contracts.models.infer_contextual_tools_v4 import (
    MAX_OPERATION_ARGUMENT_BYTES,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    ContextualModelInferenceToolsRequestV4,
    ModelInferenceUnifiedToolsResponse,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import (
    ModelToolContractCompatibility,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments import (
    normalize_tool_arguments_json,
)

# An explicit adapter claim, independent of discovery and current local availability.
TOOL_MODEL_IDS = frozenset({"qwen3.8:27b-mxfp8"})
TOOL_CONTRACTS = (
    (MODEL_INFER_TOOLS_CONTRACT_ID, MODEL_INFER_TOOLS_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST),
)
TOOL_FIELDS = frozenset({"tool_definitions", "tool_definition_set_digest", "tool_exchange"})


def is_tool_request(payload: object) -> bool:
    return isinstance(payload, Mapping) and bool(TOOL_FIELDS.intersection(payload))


def parse_request(payload: object) -> tuple[Mapping, dict]:
    # Core selects the exact package; repeat its schema, canonical form, and
    # digest checks without relaxing the contextual package's artifact requirement.
    if isinstance(payload, Mapping) and payload.get("schema_version") == 4:
        validated = ContextualModelInferenceToolsRequestV4.from_payload(payload).payload
    elif isinstance(payload, Mapping) and payload.get("schema_version") == 3:
        validated = ContextualModelInferenceToolsRequestV3.from_payload(payload).payload
    else:
        blocks = payload.get("input") if isinstance(payload, Mapping) else None
        contextual = isinstance(blocks, Sequence) and any(
            isinstance(block, Mapping) and block.get("type") == "artifact" for block in blocks
        )
        validated = validate_model_infer_tools_request_payload(payload, contextual=contextual)
    base = {
        key: value
        for key, value in validated.items()
        if key not in TOOL_FIELDS and key != "instructions"
    }
    # Reuse only the validated text/artifact formatter. The separately validated
    # instruction channel stays out of the legacy user-input codec.
    base["schema_version"] = 1
    if base.get("model", {}).get("requested_model_id") not in TOOL_MODEL_IDS:
        raise AgentToolContractValidationError("invalid_model_tools_request")
    return validated, base


def _ollama_tool_schema(node: dict) -> dict:
    # Ollama's chat renderer exposes enum to the model but drops const.
    if "const" in node:
        node["enum"] = [node.pop("const")]
    for child in node.get("properties", {}).values():
        _ollama_tool_schema(child)
    if "items" in node:
        _ollama_tool_schema(node["items"])
    return node


def chat_payload(request: Mapping, generate_payload: Mapping) -> dict:
    user = {"role": "user", "content": generate_payload["prompt"]}
    if "images" in generate_payload:
        user["images"] = generate_payload["images"]
    messages = []
    if request["schema_version"] in (3, 4):
        # Repeat the explicit instruction channel on every stateless round.
        messages.append({"role": "system", "content": request["instructions"]})
    messages.append(user)
    for entry in request["tool_exchange"]:
        if entry["kind"] == "proposal":
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "type": "function",
                            "function": {
                                "name": entry["tool_alias"],
                                "arguments": json.loads(entry["arguments_canonical_json"]),
                            },
                        }
                    ],
                }
            )
        else:
            # Includes standalone rejected-proposal observations. Never invent an
            # admitted call or promote result/diagnostic data to a user instruction.
            messages.append(
                {
                    "role": "tool",
                    "tool_name": entry["tool_alias"],
                    "content": json.dumps(dict(entry), ensure_ascii=False, separators=(",", ":")),
                }
            )
    payload = {
        "model": generate_payload["model"],
        "messages": messages,
        "stream": False,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": definition["tool_alias"],
                    "description": (
                        definition["public_name"] + "\n\n" + definition["public_description"]
                    ),
                    "parameters": _ollama_tool_schema(
                        json.loads(definition["arguments_schema_canonical_json"])
                    ),
                },
            }
            for definition in request["tool_definitions"]
        ],
    }
    if "options" in generate_payload:
        payload["options"] = generate_payload["options"]
    return payload


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous JSON")
        result[key] = value
    return result


def _integer(value: str) -> int:
    # Do not turn a forbidden argument token into an admitted integer zero.
    if value == "-0":
        raise ValueError("invalid JSON integer")
    return int(value)


def _invalid_constant(value: str) -> None:
    raise ValueError("invalid JSON constant")


def decode_chat_response(
    raw: bytes, *, expected_model_id: str, request_schema_version: int = 1
) -> ModelInferenceToolsResponse | ModelInferenceUnifiedToolsResponse:
    """Preserve legacy envelopes; select v4's larger response before validating."""
    response_type = (
        ModelInferenceUnifiedToolsResponse
        if request_schema_version == 4
        else ModelInferenceToolsResponse
    )
    response_version = 2 if request_schema_version == 4 else 1

    def malformed(reason: str = "proposal_malformed"):
        return response_type.from_payload(
            {
                "schema_version": response_version,
                "response_kind": "malformed_proposal",
                "malformed_reason": reason,
            }
        )

    try:
        response = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_int=_integer,
            parse_constant=_invalid_constant,
        )
        if (
            type(response) is not dict
            or response.get("model") != expected_model_id
            or response.get("done") is not True
            or response.get("error") is not None
            or any(response.get(key) not in (None, "") for key in ("remote_model", "remote_host"))
        ):
            return malformed()
        message = response.get("message")
        if type(message) is not dict or message.get("role") != "assistant":
            return malformed()
        text = message.get("content", "")
        calls = message.get("tool_calls", [])
        reason = response.get("done_reason")
        if type(text) is not str or type(calls) is not list or type(reason) is not str:
            return malformed()
        if len(calls) > 1:
            return malformed("proposal_batch_unsupported")
        if calls and (text or message.get("images")):
            return malformed("proposal_mixed_output")
        if message.get("images"):
            return malformed()
        if calls:
            call = calls[0]
            if (
                reason != "stop"
                or type(call) is not dict
                or call.get("type", "function") != "function"
                or type(call.get("function")) is not dict
            ):
                return malformed()
            function = call["function"]
            arguments = function.get("arguments")
            if type(arguments) is dict:
                arguments_json = json.dumps(
                    arguments, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                )
            elif type(arguments) is str:
                arguments_json = normalize_tool_arguments_json(
                    arguments,
                    max_bytes=MAX_OPERATION_ARGUMENT_BYTES
                    if request_schema_version == 4
                    else MAX_ARGUMENT_BYTES,
                )
            else:
                return malformed()
            return response_type.from_payload(
                {
                    "schema_version": response_version,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": function.get("name"),
                        "arguments_json": arguments_json,
                    },
                }
            )
        if not text and reason == "stop":
            return malformed("proposal_missing_output")
        if not reason or reason != reason.strip() or len(reason) > 64:
            return malformed()
        return response_type.from_payload(
            {
                "schema_version": response_version,
                "response_kind": "assistant",
                "assistant_text": text,
                "stop_reason": {
                    "stop": "complete",
                    "length": "max_output_tokens",
                }.get(reason, "provider_stopped"),
            }
        )
    except ValueError, TypeError, UnicodeError, RecursionError:
        return malformed()


def register_tool_contracts(context, *, provider_id: str) -> None:
    for contract_id, contract_digest in TOOL_CONTRACTS:
        context.declare_provider_contract(
            provider_id=provider_id,
            steward_plugin_id=MODEL_INFER_TOOLS_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=contract_id,
            contract_digest=contract_digest,
        )
        for model_id in sorted(TOOL_MODEL_IDS):
            context.declare_model_tool_contract_compatibility(
                facet=ModelToolContractCompatibility(
                    {
                        "schema_id": "model.infer.tool_contract_compatibility.v1",
                        "schema_version": 1,
                        "provider_id": provider_id,
                        "model_id": model_id,
                        "contract_steward_plugin_id": MODEL_INFER_TOOLS_CONTRACT_STEWARD_PLUGIN_ID,
                        "contract_id": contract_id,
                        "contract_digest": contract_digest,
                    }
                )
            )
