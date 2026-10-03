from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.models.model_inference import validate_model_infer_request_payload
from branespace.kernel.domain.models.model_inference_contextual import (
    _validate_contextual_model_infer_request_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    DEFINITION_FIELDS,
    AgentToolDefinition,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.execution.exchange import (
    MALFORMED_PROPOSAL_CODES,
    ModelToolObservationFrame,
    ModelToolResultFrame,
    validate_tool_exchange,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
    AgentToolContractValidationError,
    require_correlation_id,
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


# Additive unified catalogue. Existing validators and published digest domains stay exact.
MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID = "model.infer.contextual_tools.v4"
MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST = (
    "sha256:66c2c222f29dea6ffb045925d4c53b5ad84dfa0a21cc862ec9d0ac07385cd395"
)
MODEL_INFER_CONTEXTUAL_TOOLS_V4_SEMANTIC_PROFILE_ID = "model.infer.semantics.contextual_tools.v4"
MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID = "model.infer.request.contextual_tools.v4"
MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID = "model.infer.response.tools.v2"
MAX_UNIFIED_TOOL_DEFINITIONS = 37
MAX_UNIFIED_DEFINITION_BYTES = 1_048_576
MAX_UNIFIED_EXCHANGE_ENTRIES = 1024
MAX_UNIFIED_EXCHANGE_BYTES = 16_777_216
MAX_OPERATION_ARGUMENT_BYTES = 524_288
MAX_OPERATION_RESULT_BYTES = 3_145_728
UNIFIED_OPERATION_ARGUMENTS_SCHEMA_ID = "agent.operation.arguments_schema.v1"
UNIFIED_OPERATION_DEFINITION_SCHEMA_ID = "agent.run.sequential.bound_operation_definition.v1"
_OPERATION_ALIASES = frozenset(f"operation_{ordinal:04d}" for ordinal in range(1, 6))
_EXCHANGE_BASE = frozenset({"schema_version", "kind", "model_call_id", "tool_alias"})


@dataclass(frozen=True, slots=True, repr=False)
class UnifiedOperationArgumentsSchema:
    """Bounded portable schema data; it identifies no effect owner or route."""

    schema: Mapping[str, Any]
    canonical_json: str = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        source = bounded_json_value(self.schema, maximum_bytes=16_384, maximum_depth=32)
        try:
            checked = CapabilityContractSchema(
                UNIFIED_OPERATION_ARGUMENTS_SCHEMA_ID, "branespace.closed_json_schema.v1", source
            )
            normalized = normalize_capability_contract_schema(checked.schema)
        except CapabilityContractDeclarationValidationError:
            raise AgentToolContractValidationError("arguments_schema_invalid") from None
        if normalized.get("type") != "object":
            raise AgentToolContractValidationError("arguments_schema_invalid")

        def bounded(node):
            kind = node["type"]
            if kind == "object":
                for child in node["properties"].values():
                    bounded(child)
            elif kind == "array":
                if type(node.get("maxItems")) is not int or node["maxItems"] > 256:
                    raise AgentToolContractValidationError("arguments_schema_invalid")
                bounded(node["items"])
            elif kind == "string" and (
                type(node.get("maxLength")) is not int
                or node["maxLength"] > MAX_OPERATION_ARGUMENT_BYTES
            ):
                raise AgentToolContractValidationError("arguments_schema_invalid")

        bounded(normalized)
        canonical = canonical_json_bytes(normalized).decode("utf-8")
        bounded_text(canonical, 16_384)
        object.__setattr__(self, "schema", freeze_json_like(normalized))
        object.__setattr__(self, "canonical_json", canonical)
        object.__setattr__(
            self, "digest", tool_value_digest(UNIFIED_OPERATION_ARGUMENTS_SCHEMA_ID, normalized)
        )

    @classmethod
    def from_canonical_json(cls, source: str) -> UnifiedOperationArgumentsSchema:
        result = cls(
            parse_bounded_json(
                source, maximum_bytes=16_384, maximum_depth=32, require_canonical=True
            )
        )
        if result.canonical_json != source:
            raise AgentToolContractValidationError("arguments_schema_not_normalized")
        return result

    def validate_arguments(self, value: Any) -> Mapping[str, Any]:
        arguments = bounded_json_value(value, maximum_bytes=MAX_OPERATION_ARGUMENT_BYTES)
        try:
            validate_capability_contract_instance(
                self.schema,
                arguments,
                budget=CapabilityContractInstanceValidationBudget(
                    max_depth=16,
                    max_nodes=4096,
                    max_array_items=256,
                    max_string_utf8_bytes=MAX_OPERATION_ARGUMENT_BYTES,
                    max_integer_bits=64,
                ),
            )
        except (
            CapabilityContractDeclarationValidationError,
            CapabilityContractInstanceBudgetExceeded,
            CapabilityContractInstanceValidationError,
        ):
            raise AgentToolContractValidationError("arguments_schema_invalid") from None
        return arguments

    def parse_arguments(self, source: str) -> Mapping[str, Any]:
        return self.validate_arguments(
            parse_bounded_json(source, maximum_bytes=MAX_OPERATION_ARGUMENT_BYTES)
        )


def create_unified_operation_definition(
    *,
    tool_alias: str,
    public_name: str,
    public_description: str,
    arguments_schema: UnifiedOperationArgumentsSchema,
) -> Mapping[str, Any]:
    if type(tool_alias) is not str or tool_alias not in _OPERATION_ALIASES:
        raise AgentToolContractValidationError("invalid_tool_alias")
    if type(arguments_schema) is not UnifiedOperationArgumentsSchema:
        raise AgentToolContractValidationError("arguments_schema_invalid")
    value = {
        "tool_alias": tool_alias,
        "public_name": bounded_text(public_name, 128, minimum=1),
        "public_description": bounded_text(public_description, 2048),
        "arguments_schema_digest": arguments_schema.digest,
        "arguments_schema_canonical_json": arguments_schema.canonical_json,
    }
    return freeze_json_like(
        value
        | {"definition_digest": tool_value_digest(UNIFIED_OPERATION_DEFINITION_SCHEMA_ID, value)}
    )


def validate_unified_tool_definitions(value: Any) -> Any:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise AgentToolContractValidationError("invalid_tool_definitions")
    if len(value) > MAX_UNIFIED_TOOL_DEFINITIONS:
        raise AgentToolContractValidationError("tool_definition_limit_exceeded")
    definitions = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != DEFINITION_FIELDS:
            raise AgentToolContractValidationError("invalid_tool_definition")
        if type(item["tool_alias"]) is str and item["tool_alias"] in _OPERATION_ALIASES:
            schema = UnifiedOperationArgumentsSchema.from_canonical_json(
                item["arguments_schema_canonical_json"]
            )
            normalized = create_unified_operation_definition(
                tool_alias=item["tool_alias"],
                public_name=item["public_name"],
                public_description=item["public_description"],
                arguments_schema=schema,
            )
            if item != normalized:
                raise AgentToolContractValidationError("definition_digest_mismatch")
        else:
            normalized = AgentToolDefinition(item).payload
        definitions.append(normalized)
    aliases = [entry["tool_alias"] for entry in definitions]
    if aliases != sorted(set(aliases)):
        raise AgentToolContractValidationError("tool_definition_order_invalid")
    return bounded_json_value(definitions, maximum_bytes=MAX_UNIFIED_DEFINITION_BYTES)


def unified_tool_definition_set_digest(
    binding_set_digest: str, agent_run_binding_digest: str, definitions: Any
) -> str:
    return tool_value_digest(
        "agent.tool.unified_definition_set.v1",
        {
            "saved_profile_tool_binding_set_digest": require_digest(binding_set_digest),
            "agent_run_binding_digest": require_digest(agent_run_binding_digest),
            "tool_definitions": validate_unified_tool_definitions(definitions),
        },
    )


def validate_unified_tool_exchange(value: Any, definitions: Any) -> Any:
    tools = {entry["tool_alias"]: entry for entry in validate_unified_tool_definitions(definitions)}
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise AgentToolContractValidationError("invalid_tool_exchange")
    if len(value) > MAX_UNIFIED_EXCHANGE_ENTRIES:
        raise AgentToolContractValidationError("tool_exchange_limit_exceeded")
    pending = None
    seen = set()
    stopped = False
    entries = []
    encoded_bytes = 2
    schemas = {}
    for raw in value:
        # Validate each bounded entry separately: legacy JSON arrays/nodes stay bounded,
        # while this explicitly admitted outer sequence may contain 1024 entries.
        entry = bounded_json_value(raw, maximum_bytes=MAX_UNIFIED_EXCHANGE_BYTES)
        encoded_bytes += len(canonical_json_bytes(entry)) + bool(entries)
        if encoded_bytes > MAX_UNIFIED_EXCHANGE_BYTES:
            raise AgentToolContractValidationError("tool_exchange_limit_exceeded")
        if stopped or not isinstance(entry, Mapping) or not set(entry) >= _EXCHANGE_BASE:
            raise AgentToolContractValidationError("invalid_tool_exchange")
        if type(entry["schema_version"]) is not int or entry["schema_version"] != 1:
            raise AgentToolContractValidationError("invalid_tool_exchange")
        call = require_correlation_id(entry["model_call_id"])
        alias, kind = entry["tool_alias"], entry["kind"]
        if not isinstance(alias, str):
            raise AgentToolContractValidationError("invalid_tool_alias")
        native = alias in _OPERATION_ALIASES
        if kind == "proposal":
            if set(entry) != _EXCHANGE_BASE | {"arguments_canonical_json"}:
                raise AgentToolContractValidationError("invalid_tool_exchange")
            if pending is not None or call in seen or alias not in tools:
                raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
            schema = schemas.get(alias)
            if schema is None:
                schema = (
                    UnifiedOperationArgumentsSchema if native else AgentToolArgumentsSchema
                ).from_canonical_json(tools[alias]["arguments_schema_canonical_json"])
                schemas[alias] = schema
            arguments = parse_bounded_json(
                entry["arguments_canonical_json"],
                maximum_bytes=MAX_OPERATION_ARGUMENT_BYTES if native else MAX_ARGUMENT_BYTES,
                require_canonical=True,
            )
            schema.validate_arguments(arguments)
            pending = (call, alias)
            seen.add(call)
        elif kind in ("success", "failure"):
            frame = {key: item for key, item in entry.items() if key != "kind"}
            standalone = kind == "failure" and entry.get("stage") == "proposal"
            if kind == "failure":
                ModelToolObservationFrame(frame | ({"tool_alias": "tool_0001"} if native else {}))
                if native and not standalone and entry["recovery"] != "stop":
                    raise AgentToolContractValidationError("invalid_tool_observation")
            elif native:
                if set(entry) != _EXCHANGE_BASE | {
                    "settlement",
                    "content_class",
                    "canonical_json_content",
                }:
                    raise AgentToolContractValidationError("invalid_tool_result")
                if entry["settlement"] != "succeeded" or entry["content_class"] != "canonical_json":
                    raise AgentToolContractValidationError("invalid_tool_result")
                parse_bounded_json(
                    entry["canonical_json_content"],
                    maximum_bytes=MAX_OPERATION_RESULT_BYTES,
                    require_canonical=True,
                )
            else:
                ModelToolResultFrame(frame)
            if pending is None:
                if not standalone or call in seen:
                    raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
                seen.add(call)
            elif pending != (call, alias):
                raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
            if alias != "unknown" and alias not in tools:
                raise AgentToolContractValidationError("unknown_tool_alias")
            pending = None
            stopped = kind == "failure" and entry["recovery"] == "stop"
        else:
            raise AgentToolContractValidationError("invalid_tool_exchange")
        entries.append(entry)
    if pending is not None:
        raise AgentToolContractValidationError("tool_exchange_unsettled_proposal")
    return freeze_json_like(entries)


def validate_contextual_model_infer_tools_v4_request_payload(value: Any) -> Mapping[str, Any]:
    fields = _BASE_FIELDS | _TOOL_FIELDS | {"instructions"}
    if (
        not isinstance(value, Mapping)
        or set(value) - fields
        or not set(value) >= _TOOL_FIELDS | {"instructions"}
        or type(value.get("schema_version")) is not int
        or value["schema_version"] != 4
    ):
        raise AgentToolContractValidationError("invalid_model_tools_request")
    instructions = bounded_text(value["instructions"], MAX_MODEL_INSTRUCTIONS_BYTES, minimum=1)
    if not instructions.strip():
        raise AgentToolContractValidationError("invalid_model_tools_request")
    definitions = validate_unified_tool_definitions(value["tool_definitions"])
    exchange = validate_unified_tool_exchange(value["tool_exchange"], definitions)
    # Reuse v3 input/generation/artifact validation without widening its tools contract.
    base = {key: item for key, item in value.items() if key in _BASE_FIELDS | {"instructions"}}
    legacy = validate_contextual_model_infer_tools_v3_request_payload(
        base
        | {
            "schema_version": 3,
            "tool_definitions": [],
            "tool_exchange": [],
            "tool_definition_set_digest": require_digest(value["tool_definition_set_digest"]),
        }
    )
    return freeze_json_like(
        dict(legacy)
        | {"schema_version": 4, "tool_definitions": definitions, "tool_exchange": exchange}
    )


@dataclass(frozen=True, slots=True, repr=False)
class ContextualModelInferenceToolsRequestV4:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_contextual_model_infer_tools_v4_request_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ContextualModelInferenceToolsRequestV4:
        return cls(value)


@dataclass(frozen=True, slots=True, repr=False)
class ModelUnifiedToolProposal:
    """Untrusted proposal; exact alias, schema and authority admission remains host-owned."""

    tool_alias: str
    arguments_json: str

    def __post_init__(self) -> None:
        bounded_text(self.tool_alias, 64, minimum=1)
        bounded_text(self.arguments_json, MAX_OPERATION_ARGUMENT_BYTES, minimum=1)


def validate_model_infer_unified_tools_response_payload(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(
        value, maximum_bytes=6 * MAX_OPERATION_ARGUMENT_BYTES + 4096, maximum_depth=4
    )
    if (
        not isinstance(value, Mapping)
        or type(value.get("schema_version")) is not int
        or value["schema_version"] != 2
    ):
        raise AgentToolContractValidationError("invalid_model_tools_response")
    common = {"schema_version", "response_kind"}
    kind = value.get("response_kind")
    if kind == "assistant" and set(value) == common | {"assistant_text", "stop_reason"}:
        ModelAssistantOutput(value["assistant_text"], value["stop_reason"])
    elif kind == "tool_proposal" and set(value) == common | {"proposal"}:
        proposal = value["proposal"]
        if not isinstance(proposal, Mapping) or set(proposal) != {"tool_alias", "arguments_json"}:
            raise AgentToolContractValidationError("invalid_model_tools_response")
        ModelUnifiedToolProposal(proposal["tool_alias"], proposal["arguments_json"])
    elif kind == "malformed_proposal" and set(value) == common | {"malformed_reason"}:
        ModelMalformedProposal(value["malformed_reason"])
    else:
        raise AgentToolContractValidationError("invalid_model_tools_response")
    return freeze_json_like(value)


@dataclass(frozen=True, slots=True, repr=False)
class ModelInferenceUnifiedToolsResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_model_infer_unified_tools_response_payload(self.payload)
        )

    @classmethod
    def from_payload(cls, value: Any) -> ModelInferenceUnifiedToolsResponse:
        return cls(value)

    @property
    def result(self) -> ModelAssistantOutput | ModelUnifiedToolProposal | ModelMalformedProposal:
        if self.payload["response_kind"] == "assistant":
            return ModelAssistantOutput(self.payload["assistant_text"], self.payload["stop_reason"])
        if self.payload["response_kind"] == "tool_proposal":
            return ModelUnifiedToolProposal(**self.payload["proposal"])
        return ModelMalformedProposal(self.payload["malformed_reason"])
