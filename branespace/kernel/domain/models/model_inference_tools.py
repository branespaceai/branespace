from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.models.model_inference import validate_model_infer_request_payload
from branespace.kernel.domain.models.model_inference_contextual import (
    _validate_contextual_model_infer_request_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.declarations.definitions import validate_tool_definitions
from branespace.kernel.domain.tools.agent.execution.exchange import (
    MALFORMED_PROPOSAL_CODES,
    validate_tool_exchange,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
    AgentToolContractValidationError,
    require_digest,
)

MODEL_INFER_TOOLS_CONTRACT_ID = "model.infer.tools.v1"
MODEL_INFER_TOOLS_CONTRACT_DIGEST = (
    "sha256:cf4eb3448dec1a4c23c96311733add8a2a9dc3a6394f871d246eb3f6e7c52556"
)
MODEL_INFER_TOOLS_SEMANTIC_PROFILE_ID = "model.infer.semantics.tools.v1"
MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID = "model.infer.request.tools.v1"
MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID = "model.infer.contextual_tools.v1"
MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST = (
    "sha256:9c55a29be9de091c987d096ae9e27c4912dfbe85f786b15ba4bb1e25131f7abd"
)
MODEL_INFER_CONTEXTUAL_TOOLS_SEMANTIC_PROFILE_ID = "model.infer.semantics.contextual_tools.v1"
MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID = "model.infer.request.contextual_tools.v1"
MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID = "model.infer.contextual_tools.v2"
MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST = (
    "sha256:7e30ebd748ae99242ed60010f9b71297f12547e8250ebfa793c3bcd9e3912062"
)
MODEL_INFER_CONTEXTUAL_TOOLS_V2_SEMANTIC_PROFILE_ID = "model.infer.semantics.contextual_tools.v2"
MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID = "model.infer.request.contextual_tools.v2"
MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID = "model.infer.contextual_tools.v3"
MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST = (
    "sha256:bc67f8a7cd97b373c82e499cbefd9c70ee39f04e65a74a031f0b2a16bad8687b"
)
MODEL_INFER_CONTEXTUAL_TOOLS_V3_SEMANTIC_PROFILE_ID = "model.infer.semantics.contextual_tools.v3"
MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID = "model.infer.request.contextual_tools.v3"
MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID = "model.infer.response.tools.v1"
MODEL_INFER_TOOLS_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MAX_MODEL_INSTRUCTIONS_BYTES = 262_144

_TOOL_FIELDS = frozenset({"tool_definitions", "tool_definition_set_digest", "tool_exchange"})
_BASE_FIELDS = frozenset({"schema_version", "input", "generation", "model", "metadata"})
_STOP_REASONS = frozenset({"complete", "max_output_tokens", "provider_stopped"})


def validate_model_infer_tools_request_payload(
    value: Any, *, contextual: bool = False
) -> Mapping[str, Any]:
    return _validate_model_infer_tools_request_payload(
        value, contextual=contextual, schema_version=1, require_artifact=True
    )


def validate_contextual_model_infer_tools_v2_request_payload(value: Any) -> Mapping[str, Any]:
    return _validate_model_infer_tools_request_payload(
        value, contextual=True, schema_version=2, require_artifact=False
    )


def validate_contextual_model_infer_tools_v3_request_payload(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or "instructions" not in value:
        raise AgentToolContractValidationError("invalid_model_tools_request")
    instructions = bounded_text(value["instructions"], MAX_MODEL_INSTRUCTIONS_BYTES, minimum=1)
    if not instructions.strip():
        raise AgentToolContractValidationError("invalid_model_tools_request")
    context = {key: item for key, item in value.items() if key != "instructions"}
    validated = _validate_model_infer_tools_request_payload(
        context, contextual=True, schema_version=3, require_artifact=False
    )
    return freeze_json_like(dict(validated) | {"instructions": instructions})


def _validate_model_infer_tools_request_payload(
    value: Any, *, contextual: bool, schema_version: int, require_artifact: bool
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or set(value) - (_BASE_FIELDS | _TOOL_FIELDS):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    if not set(value) >= _TOOL_FIELDS:
        raise AgentToolContractValidationError("invalid_model_tools_request")
    if type(value.get("schema_version")) is not int or value["schema_version"] != schema_version:
        raise AgentToolContractValidationError("invalid_model_tools_request")
    blocks = value.get("input")
    if (
        not isinstance(blocks, Sequence)
        or isinstance(blocks, str | bytes)
        or not 1 <= len(blocks) <= 16
    ):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    generation = value.get("generation", {})
    if not isinstance(generation, Mapping):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    if "max_output_tokens" in generation:
        maximum = generation["max_output_tokens"]
        if type(maximum) is not int or not 1 <= maximum <= 262_144:
            raise AgentToolContractValidationError("invalid_model_tools_request")
    model = value.get("model", {})
    if not isinstance(model, Mapping):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    if "requested_model_id" in model:
        bounded_text(model["requested_model_id"], 255, minimum=1)
    definitions = validate_tool_definitions(value["tool_definitions"])
    exchange = validate_tool_exchange(value["tool_exchange"], definitions)
    set_digest = require_digest(value["tool_definition_set_digest"])
    base = {key: item for key, item in value.items() if key in _BASE_FIELDS}
    try:
        validated = (
            _validate_contextual_model_infer_request_payload(
                base, require_artifact=require_artifact, schema_version=schema_version
            )
            if contextual
            else validate_model_infer_request_payload(base)
        )
    except ValueError, TypeError, UnicodeError:
        raise AgentToolContractValidationError("invalid_model_tools_request") from None
    return freeze_json_like(
        dict(validated)
        | {
            "tool_definitions": definitions,
            "tool_definition_set_digest": set_digest,
            "tool_exchange": exchange,
        }
    )


@dataclass(frozen=True, slots=True, repr=False)
class ModelInferenceToolsRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_model_infer_tools_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ModelInferenceToolsRequest:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class ContextualModelInferenceToolsRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_infer_tools_request_payload(
                self.payload,
                contextual=True,
            ),
        )

    @classmethod
    def from_payload(cls, value: Any) -> ContextualModelInferenceToolsRequest:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class ContextualModelInferenceToolsRequestV2:
    """One exact contextual tool contract accepts text with optional real artifacts."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_contextual_model_infer_tools_v2_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ContextualModelInferenceToolsRequestV2:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class ContextualModelInferenceToolsRequestV3:
    """Explicit Engine instructions stay separate from optional-artifact context."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_contextual_model_infer_tools_v3_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ContextualModelInferenceToolsRequestV3:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class ModelToolProposal:
    """Untrusted suggestion; parsing, alias admission, and consent happen in Core."""

    tool_alias: str
    arguments_json: str

    def __post_init__(self) -> None:
        bounded_text(self.tool_alias, 64, minimum=1)
        bounded_text(self.arguments_json, MAX_ARGUMENT_BYTES, minimum=1)


@dataclass(frozen=True, slots=True, repr=False)
class ModelAssistantOutput:
    text: str
    stop_reason: str

    def __post_init__(self) -> None:
        bounded_text(self.text, MAX_RESULT_BYTES)
        if not isinstance(self.stop_reason, str) or self.stop_reason not in _STOP_REASONS:
            raise AgentToolContractValidationError("invalid_model_tools_response")
        if self.stop_reason == "complete" and not self.text:
            raise AgentToolContractValidationError("invalid_model_tools_response")


@dataclass(frozen=True, slots=True)
class ModelMalformedProposal:
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or self.reason not in MALFORMED_PROPOSAL_CODES:
            raise AgentToolContractValidationError("invalid_model_tools_response")


def validate_model_infer_tools_response_payload(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=6 * MAX_RESULT_BYTES + 4096, maximum_depth=4)
    if not isinstance(value, Mapping):
        raise AgentToolContractValidationError("invalid_model_tools_response")
    if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise AgentToolContractValidationError("invalid_model_tools_response")
    common = {"schema_version", "response_kind"}
    kind = value.get("response_kind")
    if kind == "assistant" and set(value) == common | {"assistant_text", "stop_reason"}:
        ModelAssistantOutput(value["assistant_text"], value["stop_reason"])
    elif kind == "tool_proposal" and set(value) == common | {"proposal"}:
        proposal = value["proposal"]
        if not isinstance(proposal, Mapping) or set(proposal) != {"tool_alias", "arguments_json"}:
            raise AgentToolContractValidationError("invalid_model_tools_response")
        ModelToolProposal(proposal["tool_alias"], proposal["arguments_json"])
    elif kind == "malformed_proposal" and set(value) == common | {"malformed_reason"}:
        ModelMalformedProposal(value["malformed_reason"])
    else:
        raise AgentToolContractValidationError("invalid_model_tools_response")
    return freeze_json_like(value)


@dataclass(frozen=True, slots=True, repr=False)
class ModelInferenceToolsResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_model_infer_tools_response_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ModelInferenceToolsResponse:
        return cls(value)

    @property
    def result(self) -> ModelAssistantOutput | ModelToolProposal | ModelMalformedProposal:
        if self.payload["response_kind"] == "assistant":
            return ModelAssistantOutput(self.payload["assistant_text"], self.payload["stop_reason"])
        if self.payload["response_kind"] == "tool_proposal":
            return ModelToolProposal(**self.payload["proposal"])
        return ModelMalformedProposal(self.payload["malformed_reason"])
