from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import validate_tool_definitions
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    parse_bounded_json,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_EXCHANGE_BYTES,
    MAX_EXCHANGE_ENTRIES,
    MAX_RESULT_BYTES,
    AgentToolContractValidationError,
    require_correlation_id,
    require_tool_alias,
)

TOOL_DIAGNOSTIC_CODES = frozenset(
    {
        "unknown_tool_alias",
        "invalid_arguments_json",
        "arguments_schema_invalid",
        "arguments_limit_exceeded",
        "proposal_batch_unsupported",
        "proposal_mixed_output",
        "proposal_missing_output",
        "proposal_malformed",
        "tool_unavailable",
        "binding_drifted",
        "authority_denied",
        "approval_denied",
        "approval_expired",
        "presenter_unavailable",
        "budget_exhausted",
        "catalog_stale",
        "authorization_required",
        "authorization_reconciliation_required",
        "credential_reflection_blocked",
        "provider_unavailable",
        "provider_failed",
        "response_invalid",
        "dispatch_not_started",
        "tool_rejected",
        "tool_failed",
    }
)
MALFORMED_PROPOSAL_CODES = frozenset(
    {
        "proposal_batch_unsupported",
        "proposal_mixed_output",
        "proposal_missing_output",
        "proposal_malformed",
    }
)
_BASE = frozenset({"schema_version", "kind", "model_call_id", "tool_alias"})
_FAILURE = frozenset(
    {
        "settlement",
        "failure_kind",
        "effect_certainty",
        "stage",
        "recovery",
        "diagnostic_code",
    }
)
_CONTENT = {
    "text": frozenset({"text_content"}),
    "canonical_json": frozenset({"canonical_json_content"}),
    "text_and_canonical_json": frozenset({"text_content", "canonical_json_content"}),
}


def validate_tool_exchange(value: Any, definitions: Any) -> Any:
    """Validate the public transcript shape, never its private release authority."""
    tools = {entry["tool_alias"]: entry for entry in validate_tool_definitions(definitions)}
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise AgentToolContractValidationError("invalid_tool_exchange")
    if len(value) > MAX_EXCHANGE_ENTRIES:
        raise AgentToolContractValidationError("tool_exchange_limit_exceeded")
    transcript = bounded_json_value(value, maximum_bytes=MAX_EXCHANGE_BYTES)
    pending: tuple[str, str] | None = None
    seen = set()
    stopped = False
    for entry in transcript:
        if stopped or not isinstance(entry, Mapping) or not set(entry) >= _BASE:
            raise AgentToolContractValidationError("invalid_tool_exchange")
        if type(entry["schema_version"]) is not int or entry["schema_version"] != 1:
            raise AgentToolContractValidationError("invalid_tool_exchange")
        correlation = require_correlation_id(entry["model_call_id"])
        alias = entry["tool_alias"]
        kind = entry["kind"]
        if kind == "proposal":
            if set(entry) != _BASE | {"arguments_canonical_json"}:
                raise AgentToolContractValidationError("invalid_tool_exchange")
            require_tool_alias(alias)
            if pending is not None or correlation in seen or alias not in tools:
                raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
            arguments = parse_bounded_json(
                entry["arguments_canonical_json"], require_canonical=True
            )
            schema = AgentToolArgumentsSchema.from_canonical_json(
                tools[alias]["arguments_schema_canonical_json"]
            )
            schema.validate_arguments(arguments)
            pending = (correlation, alias)
            seen.add(correlation)
        elif kind in ("success", "failure"):
            if kind == "success":
                _validate_success(entry)
            else:
                _validate_failure(entry)
            standalone = kind == "failure" and entry["stage"] == "proposal"
            if pending is None:
                if not standalone or correlation in seen:
                    raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
                seen.add(correlation)
            elif pending != (correlation, alias):
                raise AgentToolContractValidationError("tool_exchange_correlation_invalid")
            if alias == "unknown":
                if not standalone or entry["diagnostic_code"] not in (
                    MALFORMED_PROPOSAL_CODES | {"unknown_tool_alias"}
                ):
                    raise AgentToolContractValidationError("unknown_tool_alias")
            elif require_tool_alias(alias) not in tools:
                raise AgentToolContractValidationError("unknown_tool_alias")
            pending = None
            stopped = kind == "failure" and entry["recovery"] == "stop"
        else:
            raise AgentToolContractValidationError("invalid_tool_exchange")
    if pending is not None:
        raise AgentToolContractValidationError("tool_exchange_unsettled_proposal")
    return freeze_json_like(transcript)


def _validate_success(entry: Mapping[str, Any]) -> None:
    content_class = entry.get("content_class")
    fields = _CONTENT.get(content_class) if isinstance(content_class, str) else None
    if fields is None or set(entry) != _BASE | {"settlement", "content_class"} | fields:
        raise AgentToolContractValidationError("invalid_tool_result")
    if entry["settlement"] != "succeeded":
        raise AgentToolContractValidationError("invalid_tool_result")
    size = 0
    for field in fields:
        content = bounded_text(entry[field], MAX_RESULT_BYTES)
        size += len(content.encode("utf-8"))
        if field == "canonical_json_content":
            parse_bounded_json(content, maximum_bytes=MAX_RESULT_BYTES, require_canonical=True)
    if size > MAX_RESULT_BYTES:
        raise AgentToolContractValidationError("tool_result_limit_exceeded")


def _validate_failure(entry: Mapping[str, Any]) -> None:
    if set(entry) != _BASE | _FAILURE or entry["settlement"] != "failed":
        raise AgentToolContractValidationError("invalid_tool_observation")

    for field, allowed in (
        ("failure_kind", {"rejected", "unavailable", "failed"}),
        ("effect_certainty", {"no_effect", "confirmed_effect"}),
        ("stage", {"proposal", "admission", "dispatch", "response"}),
        ("recovery", {"continue", "repair", "disable_tool", "stop"}),
        ("diagnostic_code", TOOL_DIAGNOSTIC_CODES),
    ):
        if not isinstance(entry[field], str) or entry[field] not in allowed:
            raise AgentToolContractValidationError("invalid_tool_observation")
    if entry["effect_certainty"] == "confirmed_effect" and (
        entry["recovery"] != "stop" or entry["stage"] == "proposal"
    ):
        raise AgentToolContractValidationError("invalid_tool_observation")
    if entry["stage"] == "proposal" and (
        entry["failure_kind"] != "rejected" or entry["effect_certainty"] != "no_effect"
    ):
        raise AgentToolContractValidationError("invalid_tool_observation")


@dataclass(frozen=True, slots=True, repr=False)
class ModelToolResultFrame:
    """Untrusted result data, without a transcript selector or release authority."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=6 * MAX_RESULT_BYTES + 4096)
        if not isinstance(value, Mapping) or "kind" in value:
            raise AgentToolContractValidationError("invalid_tool_result")
        entry = dict(value) | {"kind": "success"}
        _validate_success(entry)
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            raise AgentToolContractValidationError("invalid_tool_result")
        require_tool_alias(value["tool_alias"])
        require_correlation_id(value["model_call_id"])
        object.__setattr__(self, "payload", value)


@dataclass(frozen=True, slots=True)
class ModelToolObservationFrame:
    """Closed known-failure metadata; raw input, output, and uncertainty are absent."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if not isinstance(value, Mapping) or "kind" in value:
            raise AgentToolContractValidationError("invalid_tool_observation")
        entry = dict(value) | {"kind": "failure"}
        _validate_failure(entry)
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            raise AgentToolContractValidationError("invalid_tool_observation")
        require_correlation_id(value["model_call_id"])
        if value["tool_alias"] == "unknown":
            if value["stage"] != "proposal" or value["diagnostic_code"] not in (
                MALFORMED_PROPOSAL_CODES | {"unknown_tool_alias"}
            ):
                raise AgentToolContractValidationError("unknown_tool_alias")
        else:
            require_tool_alias(value["tool_alias"])
        object.__setattr__(self, "payload", value)
