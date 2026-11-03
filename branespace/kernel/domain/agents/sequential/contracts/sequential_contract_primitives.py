"""Private primitives shared by closed ADR-123 sequential values."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    validate_agent_run_initiator_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like

AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION = 1
AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID = "agent.run.sequential.worker_settings.v1"
AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID = "agent.run.sequential.computer_plan.v1"
AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID = "agent.run.sequential.memory_recall_result.v1"
AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_SIZE_SHADOW_SCHEMA_ID = (
    "agent.run.sequential.memory_recall_size_shadow.v1"
)
AGENT_RUN_SEQUENTIAL_MODEL_CALLBACK_RESULT_SCHEMA_ID = (
    "agent.run.sequential.model_callback_result.v1"
)
AGENT_RUN_SEQUENTIAL_CALLBACK_ERROR_SCHEMA_ID = "agent.run.sequential.callback_error.v1"
AGENT_RUN_SEQUENTIAL_MOVE_METADATA_SCHEMA_ID = "agent.run.sequential.move_metadata.v1"
AGENT_RUN_SEQUENTIAL_MODEL_INPUT_SELECTION_SCHEMA_ID = (
    "agent.run.sequential.model_input_selection.v1"
)
SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE = (
    "kernel.agent.move.sequential_model_input_selection.recorded"
)
AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_INTENT_SCHEMA_ID = (
    "agent.run.sequential.model_inference_intent.v1"
)
AGENT_RUN_SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID = "agent.run.sequential.terminal_closure.v1"
AGENT_RUN_SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID = "agent.run.sequential.observation_claim.v1"
AGENT_RUN_SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID = "agent.run.sequential.observation_terminal.v1"
AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID = "agent.run.sequential.response.v1"
AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID = "agent.run.sequential.command_result.v1"
AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID = "agent.run.sequential.inspection.v1"
AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID = "agent.run.sequential.move_page.v1"
AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID = "agent.run.sequential.move_inspection_item.v1"

AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID = "computer.execute.predicate.run_delegated.v1"
AGENT_RUN_SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID = (
    "computer.output_to_agent_bound_model_and_local_operator.v1"
)

AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE = "agent.run.memory_recall.v1"
AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE = "agent.run.model_inference.v1"
AGENT_RUN_SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE = "agent.run.computer_execution.v1"
AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE = "agent.run.image_generation.v1"
AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE = "agent.run.web_search.v1"

AGENT_RUN_SEQUENTIAL_MAX_IDENTIFIER_UTF8_BYTES = 255
AGENT_RUN_SEQUENTIAL_MAX_PROVIDER_RESULT_BYTES = 1_048_576
AGENT_RUN_SEQUENTIAL_MAX_MOVE_PAGE_SIZE = 256

SIGNED_64_MIN = -(1 << 63)
SIGNED_64_MAX = (1 << 63) - 1
SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
UTC_SECONDS_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    re.ASCII,
)

CALLBACK_ROLES = frozenset(
    {
        "memory_recall",
        "model_inference",
        "computer_execution",
        "image_generation",
        "web_search",
    }
)
CALLBACK_REASONS = frozenset(
    {
        "cancelled",
        "authority_denied",
        "binding_changed",
        "unavailable",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
        "protocol_invalid",
    }
)
FAILURE_REASONS = frozenset(
    {
        "agent_result_invalid",
        "worker_launch_failed",
        "worker_failed",
        "worker_protocol_invalid",
        "callback_invalid",
        "binding_or_authority_changed",
        "memory_recall_failed",
        "model_inference_failed",
        "computer_admission_invalid",
        "computer_delegation_expired",
        "computer_delegation_exhausted",
        "computer_operation_approval_denied",
        "computer_operation_approval_expired",
        "computer_resource_unavailable",
        "image_generation_failed",
        "web_search_failed",
    }
)
CANCELLATION_REASONS = frozenset({"operator_cancelled", "outer_authority_revoked", "host_shutdown"})
MOVE_TYPES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        AGENT_RUN_SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
        AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }
)


class AgentRunSequentialContractValidationError(ValueError):
    """Raised when one closed ADR-123 sequential value is invalid."""


def exact_object(value: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    if type(value) not in {dict, MappingProxyType}:
        raise AgentRunSequentialContractValidationError(f"{label} must be an exact object.")
    if any(type(key) is not str for key in value):
        raise AgentRunSequentialContractValidationError(f"{label} keys must be exact strings.")
    if set(value) != fields:
        raise AgentRunSequentialContractValidationError(f"{label} fields are invalid.")
    return dict(value)


def exact_array(value: Any, label: str) -> Sequence[Any]:
    if type(value) not in {list, FrozenJsonArray}:
        raise AgentRunSequentialContractValidationError(f"{label} must be an exact array.")
    return value


def strict_json_snapshot(value: Any, label: str) -> Any:
    try:
        return _strict_json_snapshot_inner(value, active=set())
    except AgentRunSequentialContractValidationError:
        raise
    except Exception as exc:
        raise AgentRunSequentialContractValidationError(f"{label} is invalid.") from exc


def _strict_json_snapshot_inner(value: Any, *, active: set[int]) -> Any:
    if value is None or type(value) is bool or type(value) is str:
        if type(value) is str:
            require_unicode_scalars("JSON string", value)
        return value
    if type(value) is int:
        if not SIGNED_64_MIN <= value <= SIGNED_64_MAX:
            raise AgentRunSequentialContractValidationError(
                "JSON integer is outside signed-64-bit range."
            )
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise AgentRunSequentialContractValidationError("JSON number must be finite.")
        return value
    if type(value) in {dict, MappingProxyType}:
        identity = id(value)
        if identity in active:
            raise AgentRunSequentialContractValidationError("JSON value must not be cyclic.")
        active.add(identity)
        try:
            if any(type(key) is not str for key in value):
                raise AgentRunSequentialContractValidationError(
                    "JSON object keys must be exact strings."
                )
            return {
                key: _strict_json_snapshot_inner(item, active=active) for key, item in value.items()
            }
        finally:
            active.remove(identity)
    if type(value) in {list, FrozenJsonArray}:
        identity = id(value)
        if identity in active:
            raise AgentRunSequentialContractValidationError("JSON value must not be cyclic.")
        active.add(identity)
        try:
            return [_strict_json_snapshot_inner(item, active=active) for item in value]
        finally:
            active.remove(identity)
    raise AgentRunSequentialContractValidationError("value must contain exact JSON types.")


def freeze(value: Any) -> Any:
    return freeze_json_like(value)


def schema(payload: Mapping[str, Any], schema_id: str) -> None:
    literal("schema_id", payload["schema_id"], schema_id)
    literal("schema_version", payload["schema_version"], AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION)


def literal(field_name: str, value: Any, expected: Any) -> Any:
    if type(value) is not type(expected) or value != expected:
        raise AgentRunSequentialContractValidationError(f"{field_name} is unsupported.")
    return value


def enum(field_name: str, value: Any, accepted: frozenset[str] | set[str]) -> str:
    if type(value) is not str or value not in accepted:
        raise AgentRunSequentialContractValidationError(f"{field_name} is unsupported.")
    return value


def text(
    field_name: str,
    value: Any,
    *,
    maximum: int = AGENT_RUN_SEQUENTIAL_MAX_IDENTIFIER_UTF8_BYTES,
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be non-empty and unpadded."
        )
    require_unicode_scalars(field_name, value)
    if len(value.encode("utf-8")) > maximum:
        raise AgentRunSequentialContractValidationError(f"{field_name} exceeds its byte limit.")
    return value


def free_text(field_name: str, value: Any, *, maximum: int) -> str:
    if type(value) is not str or not value:
        raise AgentRunSequentialContractValidationError(f"{field_name} must be non-empty text.")
    require_unicode_scalars(field_name, value)
    if len(value.encode("utf-8")) > maximum:
        raise AgentRunSequentialContractValidationError(f"{field_name} exceeds its byte limit.")
    return value


def require_unicode_scalars(field_name: str, value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def uuid(field_name: str, value: Any) -> str:
    if type(value) is not str or len(value) != 36:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def optional_uuid(field_name: str, value: Any) -> str | None:
    return None if value is None else uuid(field_name, value)


def sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or SHA256_PATTERN.fullmatch(value) is None:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def integer(
    field_name: str,
    value: Any,
    *,
    minimum: int = SIGNED_64_MIN,
    maximum: int = SIGNED_64_MAX,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be an integer in the supported range."
        )
    return value


def timestamp(field_name: str, value: Any) -> str:
    if type(value) is not str or UTC_SECONDS_PATTERN.fullmatch(value) is None:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be UTC RFC 3339 seconds."
        )
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be UTC RFC 3339 seconds."
        ) from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise AgentRunSequentialContractValidationError(
            f"{field_name} must be UTC RFC 3339 seconds."
        )
    return value


def required_false(field_name: str, value: Any) -> None:
    if value is not False:
        raise AgentRunSequentialContractValidationError(f"{field_name} must be false.")


def required_true(field_name: str, value: Any) -> None:
    if value is not True:
        raise AgentRunSequentialContractValidationError(f"{field_name} must be true.")


def profile(payload: Mapping[str, Any]) -> None:
    # Parsing the additive profiles' durable facts does not publish them through
    # legacy admission, delegation, inspection, or retained-session dispatch.
    if payload["execution_profile"] not in (
        AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
        | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise AgentRunSequentialContractValidationError("execution_profile is unsupported.")


def durable_flags(payload: Mapping[str, Any]) -> None:
    required_false("payload_persisted", payload["payload_persisted"])
    required_false("response_data_persisted", payload["response_data_persisted"])


def local_initiator(value: Any, *, remote=False) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "initiator")
    if type(snapshot) is not dict:
        raise AgentRunSequentialContractValidationError("initiator is invalid.")
    try:
        initiator = validate_agent_run_initiator_payload(snapshot)
    except AgentRunContractValidationError as exc:
        raise AgentRunSequentialContractValidationError("initiator is invalid.") from exc
    if remote:
        if initiator["kind"] != "remote_channel":
            raise AgentRunSequentialContractValidationError("remote initiator is invalid.")
        return initiator
    if (
        initiator["kind"] != "local_operator"
        or initiator["actor_id"] != "local.node.operator"
        or initiator["command_origin"] not in ("local.cli", "local.http")
        or initiator["authority_mode"] != "direct_command"
        or initiator["caller_plugin_id"] is not None
    ):
        raise AgentRunSequentialContractValidationError("initiator is invalid.")
    return initiator


def canonical_limit(value: Any, *, maximum: int, label: str) -> None:
    try:
        size = len(canonical_json_bytes(value))
    except Exception as exc:
        raise AgentRunSequentialContractValidationError(f"{label} is not canonical JSON.") from exc
    if size > maximum:
        raise AgentRunSequentialContractValidationError(f"{label} exceeds its byte limit.")


def common_durable_identity(payload: Mapping[str, Any]) -> None:
    uuid("invocation_id", payload["invocation_id"])
    text("agent_provider_id", payload["agent_provider_id"])
    text("agent_provider_plugin_id", payload["agent_provider_plugin_id"])
    profile(payload)
    sha256("binding_digest", payload["binding_digest"])
    sha256("authority_scope_digest", payload["authority_scope_digest"])


def validate_text_blocks(
    value: Any,
    *,
    label: str,
    allow_empty_text: bool,
) -> list[dict[str, Any]]:
    blocks = exact_array(value, label)
    if not blocks:
        raise AgentRunSequentialContractValidationError(f"{label} must not be empty.")
    normalized: list[dict[str, Any]] = []
    for item in blocks:
        block = exact_object(item, frozenset({"type", "text"}), f"{label} block")
        literal("type", block["type"], "text")
        block_text = block["text"]
        if type(block_text) is not str or (not allow_empty_text and not block_text):
            raise AgentRunSequentialContractValidationError(f"{label} text is invalid.")
        require_unicode_scalars(f"{label} text", block_text)
        normalized.append(block)
    return normalized
