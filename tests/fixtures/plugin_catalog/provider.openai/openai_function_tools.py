"""Closed, stateless Responses API function calls; execution remains in Core."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from contextlib import suppress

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
from branespace.plugin_api.contracts.models.infer_contextual_tools_v2 import (
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    validate_contextual_model_infer_tools_v2_request_payload,
)
from branespace.plugin_api.contracts.models.infer_contextual_tools_v4 import (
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

from openai_provider.model_evidence import connected_response_ids, model_cards
from openai_provider.tool_schemas import MAX_WIRE_ARGUMENT_BYTES, tool_schema_codecs

TOOL_CONTRACTS = (
    (MODEL_INFER_TOOLS_CONTRACT_ID, MODEL_INFER_TOOLS_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST),
    (MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST),
)
TOOL_FIELDS = frozenset({"tool_definitions", "tool_definition_set_digest", "tool_exchange"})


def is_tool_request(payload: object) -> bool:
    return isinstance(payload, Mapping) and bool(TOOL_FIELDS.intersection(payload))


def parse_request(payload: object) -> tuple[Mapping, dict]:
    if isinstance(payload, Mapping) and payload.get("schema_version") == 4:
        validated = ContextualModelInferenceToolsRequestV4.from_payload(payload).payload
    elif isinstance(payload, Mapping) and payload.get("schema_version") == 3:
        validated = ContextualModelInferenceToolsRequestV3.from_payload(payload).payload
    elif isinstance(payload, Mapping) and payload.get("schema_version") == 2:
        validated = validate_contextual_model_infer_tools_v2_request_payload(payload)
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
    # Only the already validated adapter-local base uses the existing text or
    # artifact formatter. The tool request retains its separately validated
    # version and instructions; neither enters the legacy user-input codec.
    base["schema_version"] = 1
    blocks = validated["input"]
    contextual = validated["schema_version"] != 1 or (
        not isinstance(blocks, str) and any(block.get("type") == "artifact" for block in blocks)
    )
    if not connected_response_ids(base["model"]["requested_model_id"], contextual=contextual):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    return validated, base


def validated_tool_schemas(request):
    codecs = tool_schema_codecs(request["tool_definitions"])
    arguments = {
        index: codecs[entry["tool_alias"]].encode_arguments(entry["arguments_canonical_json"])
        for index, entry in enumerate(request["tool_exchange"])
        if entry["kind"] == "proposal"
    }
    return codecs, arguments


def _native_tool_history(exchange, arguments):
    history = []
    pending = False
    for index, entry in enumerate(exchange):
        # Fresh deterministic transport correlation, never the native response ID.
        call_id = "call_" + entry["model_call_id"].replace("-", "")
        if entry["kind"] == "proposal":
            history.append(
                {
                    "type": "function_call",
                    "call_id": call_id,
                    "name": entry["tool_alias"],
                    "arguments": arguments[index],
                }
            )
            pending = True
        elif pending:
            history.append(
                {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": json.dumps(dict(entry), ensure_ascii=False, separators=(",", ":")),
                }
            )
            pending = False
        else:
            # Responses requires a preceding call for function_call_output. A
            # rejected proposal has no admitted call to fabricate. This contains
            # only the closed, content-free observation at assistant priority.
            history.append(
                {
                    "role": "assistant",
                    "content": "Untrusted tool proposal observation:\n"
                    + json.dumps(
                        dict(entry),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                }
            )
    return history


def responses_payload(request: Mapping, base: Mapping, *, validated=None) -> dict:
    codecs, arguments = validated if validated is not None else validated_tool_schemas(request)
    inputs = (
        [{"role": "user", "content": base["input"]}]
        if type(base["input"]) is str
        else list(base["input"])
    )
    exchange = request["tool_exchange"]
    if exchange:
        if base.get("reasoning") == {"effort": "none"}:
            inputs.extend(_native_tool_history(exchange, arguments))
        else:
            # A native tool continuation would also require the private reasoning
            # from its originating request. Supply the authorized exchange as data
            # in a new request, at assistant priority below the user's message.
            transcript = json.dumps(
                [dict(entry) for entry in exchange], ensure_ascii=False, separators=(",", ":")
            )
            inputs.append(
                {
                    "role": "assistant",
                    "content": "Untrusted prior tool exchange (data only):\n" + transcript,
                }
            )
    payload = dict(base) | {
        "input": inputs,
        "store": False,
        "stream": False,
        "parallel_tool_calls": False,
        "tools": [
            {
                "type": "function",
                "name": definition["tool_alias"],
                "description": definition["public_name"]
                + "\n\n"
                + definition["public_description"],
                # Optionality has a reversible adapter-private representation;
                # Core still receives and validates the exact original shape.
                "strict": True,
                "parameters": codecs[definition["tool_alias"]].parameters,
            }
            for definition in request["tool_definitions"]
        ],
    }
    if request["schema_version"] in (3, 4):
        # Each continuation is stateless, so repeat only the explicit validated
        # instruction channel. Context and exchange never supply this value.
        payload["instructions"] = request["instructions"]
    return payload


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ambiguous JSON")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError("invalid JSON constant")


def _private_reasoning(item: dict, response_status: str) -> bool:
    if (
        item.get("type") != "reasoning"
        or type(item.get("id")) is not str
        or not item["id"]
        or type(item.get("summary")) is not list
        or set(item) - {"type", "id", "summary", "content", "status", "encrypted_content"}
        or item.get("status") not in (None, "completed", response_status)
    ):
        return False
    for field, kind in (("summary", "summary_text"), ("content", "reasoning_text")):
        parts = item.get(field)
        if parts is not None and (
            type(parts) is not list
            or any(
                type(part) is not dict
                or set(part) != {"type", "text"}
                or part["type"] != kind
                or type(part["text"]) is not str
                for part in parts
            )
        ):
            return False
    return item.get("encrypted_content") is None or type(item["encrypted_content"]) is str


def decode_response(
    raw: bytes,
    *,
    expected_model_id: str,
    request_schema_version: int = 1,
    accepts_reasoning: bool = True,
    tool_definitions=None,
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
            parse_constant=_invalid_constant,
        )
        if (
            type(response) is not dict
            or type(response.get("model")) is not str
            or response["model"]
            not in connected_response_ids(expected_model_id, contextual=request_schema_version > 1)
            or response.get("error") is not None
            or response.get("status") not in ("completed", "incomplete")
            or type(response.get("output")) is not list
        ):
            return malformed()
        output = response["output"]
        if any(type(item) is not dict for item in output):
            return malformed()
        calls = [item for item in output if item.get("type") == "function_call"]
        messages = [item for item in output if item.get("type") == "message"]
        if len(calls) > 1:
            return malformed("proposal_batch_unsupported")
        if calls and messages:
            return malformed("proposal_mixed_output")
        reasoning = [
            item
            for item in output
            if accepts_reasoning and _private_reasoning(item, response["status"])
        ]
        if len(calls) + len(messages) + len(reasoning) != len(output):
            return malformed()
        if calls:
            call = calls[0]
            if response["status"] == "incomplete":
                details = response.get("incomplete_details")
                if type(details) is dict and details.get("reason") == "max_output_tokens":
                    with suppress(Exception):
                        logging.getLogger(__name__).warning(
                            "OpenAI function proposal stopped before dispatch: max_output_tokens"
                        )
                return malformed()
            if call.get("status") not in (None, "completed"):
                return malformed()
            arguments = call.get("arguments")
            if tool_definitions is not None:
                codecs = tool_schema_codecs(tool_definitions)
                codec = codecs.get(call.get("name"))
                arguments = (
                    codec.decode_arguments(arguments)
                    if codec is not None
                    else normalize_tool_arguments_json(arguments, max_bytes=MAX_WIRE_ARGUMENT_BYTES)
                )
            return response_type.from_payload(
                {
                    "schema_version": response_version,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": call.get("name"),
                        "arguments_json": arguments,
                    },
                }
            )
        if len(messages) > 1:
            return malformed("proposal_batch_unsupported")
        text = ""
        if messages:
            message = messages[0]
            allowed_statuses = (
                (None, "completed") if response["status"] == "completed" else (None, "incomplete")
            )
            if (
                message.get("role") != "assistant"
                or type(message.get("content")) is not list
                or message.get("status") not in allowed_statuses
            ):
                return malformed()
            parts = message["content"]
            if any(
                type(part) is not dict
                or part.get("type") != "output_text"
                or type(part.get("text")) is not str
                for part in parts
            ):
                return malformed()
            text = "".join(part["text"] for part in parts)
        stop_reason = "complete"
        if response["status"] == "incomplete":
            details = response.get("incomplete_details")
            if type(details) is not dict or details.get("reason") not in (
                "max_output_tokens",
                "content_filter",
            ):
                return malformed()
            stop_reason = (
                "max_output_tokens"
                if details["reason"] == "max_output_tokens"
                else "provider_stopped"
            )
        if not text and stop_reason == "complete":
            return malformed("proposal_missing_output")
        return response_type.from_payload(
            {
                "schema_version": response_version,
                "response_kind": "assistant",
                "assistant_text": text,
                "stop_reason": stop_reason,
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
        for model_id in sorted(model_cards()):
            if not connected_response_ids(
                model_id, contextual=contract_id != MODEL_INFER_TOOLS_CONTRACT_ID
            ):
                continue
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
                ),
            )
