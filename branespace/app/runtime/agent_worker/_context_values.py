"""Immutable values and validation for the private sequential worker context."""

from __future__ import annotations

import json
import math
import unicodedata
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.computer.resources.computer_resources import (
    validate_computer_execution_response_payload,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    IMAGE_GENERATE_MEDIA_TYPES,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_MAX_ANSWER_CHARACTERS,
    WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
    WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_URL_BYTES,
    normalize_web_search_source_url,
)

__all__: tuple[str, ...] = ()

_SETTINGS_SCHEMA_ID = "agent.run.sequential.worker_settings.v1"
_COMPUTER_PLAN_SCHEMA_ID = "agent.run.sequential.computer_plan.v1"
_MODEL_RESULT_SCHEMA_ID = "agent.run.sequential.model_callback_result.v1"
_COMPUTER_RESULT_SCHEMA_ID = "agent.run.sequential.computer_callback_result.v1"
_IMAGE_GENERATION_RESULT_SCHEMA_ID = "agent.run.sequential.image_generation_result.v1"
_WEB_SEARCH_RESULT_SCHEMA_ID = "agent.run.sequential.web_search_result.v1"
_FRAME_BYTES = 4_194_304
_MODEL_RESULT_BYTES = 2_097_152
_COMPUTER_RESULT_BYTES = 3_145_728
_NATIVE_TOOL_RESULT_BYTES = 524_288
_ACTIVITY_ITEM_BYTES = 16 * 1024
_SIGNED_64_MAX = (1 << 63) - 1
_MAPPING_PROXY_TYPE = type(MappingProxyType({}))
_ACTIVITY_KINDS = frozenset(
    {
        "status",
        "reasoning_summary",
        "tool_started",
        "tool_progress",
        "tool_completed",
        "tool_failed",
    }
)


class _ContextProtocolViolation(ValueError):
    pass


def _freeze_request(value: Any) -> MappingProxyType:
    request = AgentRunRequest.from_sequential_payload(value)
    frozen = _freeze_json(to_json_compatible(request.payload))
    _require_mapping(frozen)
    _require_canonical_bound(frozen, 1_048_576)
    return frozen


def _freeze_settings(value: Any) -> MappingProxyType:
    frozen = _freeze_json(value)
    _require_mapping(frozen)
    expected = {
        "schema_id",
        "schema_version",
        "plugin_id",
        "plugin_version",
        "manifest_digest",
        "revision",
        "settings",
    }
    if (
        set(frozen) != expected
        or frozen["schema_id"] != _SETTINGS_SCHEMA_ID
        or frozen["schema_version"] != 1
    ):
        raise ValueError("sequential worker settings are invalid.")
    for field in ("plugin_id", "plugin_version"):
        _require_nonempty_text(frozen[field])
    _require_digest(frozen["manifest_digest"])
    revision = frozen["revision"]
    if revision is not None:
        _require_nonempty_text(revision)
    _require_mapping(frozen["settings"])
    if revision is None and frozen["settings"]:
        raise ValueError("null settings revision requires an empty object.")
    _require_canonical_bound(frozen, 1_048_576)
    return frozen


def _freeze_computer_plan(value: Any) -> MappingProxyType:
    frozen = _freeze_json(value)
    _require_mapping(frozen)
    expected = {
        "schema_id",
        "schema_version",
        "role_alias",
        "safe_resource_descriptor",
        "approved_cwd",
        "approved_predicates",
        "allowance_total",
        "delegation_expires_at",
        "principal_class",
        "computer_output_flow_id",
        "mediated_callbacks_only",
        "agent_worker_containment",
    }
    if (
        set(frozen) != expected
        or frozen["schema_id"] != _COMPUTER_PLAN_SCHEMA_ID
        or frozen["schema_version"] != 1
    ):
        raise ValueError("sequential worker computer plan is invalid.")
    if (
        frozen["role_alias"] != "computer"
        or frozen["principal_class"] != "current_user"
        or frozen["mediated_callbacks_only"] is not True
        or frozen["agent_worker_containment"] != "none"
    ):
        raise ValueError("sequential worker computer plan literals are invalid.")
    _require_mapping(frozen["safe_resource_descriptor"])
    predicates = frozen["approved_predicates"]
    if type(predicates) is not tuple or not 1 <= len(predicates) <= 16:
        raise ValueError("sequential worker computer predicates are invalid.")
    for predicate in predicates:
        _require_mapping(predicate)
    if (
        type(frozen["allowance_total"]) is not int
        or not 1 <= frozen["allowance_total"] <= MAX_EXACT_INTEGER
    ):
        raise ValueError("sequential worker computer allowance is invalid.")
    for field in ("approved_cwd", "delegation_expires_at", "computer_output_flow_id"):
        _require_nonempty_text(frozen[field])
    _require_canonical_bound(frozen, _FRAME_BYTES)
    return frozen


def _freeze_plugin_blocks(value: Any, *, require_non_empty: bool) -> tuple[MappingProxyType, ...]:
    if type(value) is not tuple or (require_non_empty and not value):
        raise _ContextProtocolViolation("content blocks must be a non-empty exact tuple.")
    frozen: list[MappingProxyType] = []
    for block in value:
        if type(block) not in {dict, _MAPPING_PROXY_TYPE}:
            raise _ContextProtocolViolation("content blocks must contain exact mappings.")
        copied = _freeze_json(block)
        _validate_text_block(copied, require_non_empty=require_non_empty)
        frozen.append(copied)
    result = tuple(frozen)
    _require_canonical_bound(result, _FRAME_BYTES)
    return result


def _validate_frozen_blocks(value: Any, *, require_non_empty: bool) -> None:
    if type(value) is not tuple or (require_non_empty and not value):
        raise ValueError("content blocks are invalid.")
    for block in value:
        _validate_text_block(block, require_non_empty=require_non_empty)


def _validate_text_block(value: Any, *, require_non_empty: bool) -> None:
    _require_mapping(value)
    if set(value) != {"type", "text"} or value["type"] != "text":
        raise _ContextProtocolViolation("text block is invalid.")
    _require_unicode_text(value["text"], allow_empty=not require_non_empty)


def _freeze_generation(value: Any) -> MappingProxyType:
    if type(value) is not dict or set(value) - {"max_output_tokens"}:
        raise _ContextProtocolViolation("model generation is invalid.")
    if "max_output_tokens" in value:
        count = value["max_output_tokens"]
        if type(count) is not int or not 1 <= count <= _SIGNED_64_MAX:
            raise _ContextProtocolViolation("model generation limit is invalid.")
    return _freeze_json(value)


def _validate_model_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(value, frozenset({"schema_id", "schema_version", "output", "stop_reason"}))
    if value["schema_id"] != _MODEL_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("model callback result identity is invalid.")
    output = value["output"]
    if type(output) is not list or not output:
        raise _ContextProtocolViolation("model callback output is invalid.")
    frozen_output = tuple(_freeze_json(block) for block in output)
    _validate_frozen_blocks(frozen_output, require_non_empty=False)
    if value["stop_reason"] not in {None, "complete", "max_output_tokens", "provider_stopped"}:
        raise _ContextProtocolViolation("model callback stop reason is invalid.")
    frozen = MappingProxyType(
        {
            "schema_id": _MODEL_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "output": frozen_output,
            "stop_reason": value["stop_reason"],
        }
    )
    _require_canonical_bound(frozen, _MODEL_RESULT_BYTES)
    return frozen


def _validate_image_generation_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset({"schema_id", "schema_version", "artifact"}),
    )
    if value["schema_id"] != _IMAGE_GENERATION_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("image generation result identity is invalid.")
    artifact = value["artifact"]
    _require_exact_dict(
        artifact,
        frozenset({"display_name", "media_type", "size_bytes", "sha256"}),
    )
    name = _require_safe_basename(artifact["display_name"])
    media_type = artifact["media_type"]
    if media_type not in IMAGE_GENERATE_MEDIA_TYPES:
        raise _ContextProtocolViolation("image generation media type is invalid.")
    size_bytes = artifact["size_bytes"]
    if type(size_bytes) is not int or not 1 <= size_bytes <= IMAGE_GENERATE_MAX_CONTENT_BYTES:
        raise _ContextProtocolViolation("image generation byte size is invalid.")
    digest = _require_digest(artifact["sha256"])
    frozen = MappingProxyType(
        {
            "schema_id": _IMAGE_GENERATION_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "artifact": MappingProxyType(
                {
                    "display_name": name,
                    "media_type": media_type,
                    "size_bytes": size_bytes,
                    "sha256": digest,
                }
            ),
        }
    )
    _require_canonical_bound(frozen, _NATIVE_TOOL_RESULT_BYTES)
    return frozen


def _validate_web_search_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset({"schema_id", "schema_version", "answer", "sources"}),
    )
    if value["schema_id"] != _WEB_SEARCH_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("web search result identity is invalid.")
    answer = _require_bounded_tool_text(
        value["answer"],
        label="web search answer",
        maximum_characters=WEB_SEARCH_MAX_ANSWER_CHARACTERS,
        maximum_bytes=WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    )
    sources = value["sources"]
    if type(sources) is not list or not 1 <= len(sources) <= 8:
        raise _ContextProtocolViolation("web search sources are invalid.")
    normalized_sources: list[MappingProxyType] = []
    seen_urls: set[str] = set()
    for ordinal, source in enumerate(sources, start=1):
        _require_exact_dict(
            source,
            frozenset({"source_ordinal", "title", "url"}),
        )
        if source["source_ordinal"] != ordinal:
            raise _ContextProtocolViolation("web search source ordinal is invalid.")
        title = _require_bounded_tool_text(
            source["title"],
            label="web search source title",
            maximum_characters=WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
        )
        if title != title.strip():
            raise _ContextProtocolViolation("web search source title is invalid.")
        url = _require_bounded_tool_text(
            source["url"],
            label="web search source URL",
            maximum_characters=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
        )
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or url != normalize_web_search_source_url(url)
            or url in seen_urls
        ):
            raise _ContextProtocolViolation("web search source URL is invalid.")
        seen_urls.add(url)
        normalized_sources.append(
            MappingProxyType(
                {
                    "source_ordinal": ordinal,
                    "title": title,
                    "url": url,
                }
            )
        )
    frozen = MappingProxyType(
        {
            "schema_id": _WEB_SEARCH_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "answer": answer,
            "sources": tuple(normalized_sources),
        }
    )
    _require_canonical_bound(frozen, _NATIVE_TOOL_RESULT_BYTES)
    return frozen


def _require_bounded_tool_text(
    value: Any,
    *,
    label: str,
    maximum_characters: int,
    maximum_bytes: int,
) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > maximum_characters
        or len(value.encode("utf-8")) > maximum_bytes
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise _ContextProtocolViolation(f"{label} is invalid.")
    return value


def _require_safe_basename(value: Any) -> str:
    name = _require_bounded_tool_text(
        value,
        label="image display name",
        maximum_characters=255,
        maximum_bytes=255,
    )
    if (
        unicodedata.normalize("NFC", name) != name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or any(not character.isprintable() for character in name)
        or name != name.strip()
        or not name.casefold().endswith((".png", ".jpg", ".jpeg", ".webp"))
    ):
        raise _ContextProtocolViolation("image display name is invalid.")
    return name


def _freeze_computer_request(value: Any) -> MappingProxyType:
    if type(value) is not dict:
        raise _ContextProtocolViolation("computer request must be an exact mapping.")
    if (
        set(value) != {"schema_version", "executable", "arguments", "cwd"}
        or value["schema_version"] != 1
    ):
        raise _ContextProtocolViolation("computer request is invalid.")
    for field in ("executable", "cwd"):
        _require_nonempty_text(value[field])
    arguments = value["arguments"]
    if type(arguments) not in {list, tuple} or len(arguments) > 128:
        raise _ContextProtocolViolation("computer request arguments are invalid.")
    for argument in arguments:
        _require_unicode_text(argument, allow_empty=True)
    frozen = _freeze_json(value)
    _require_canonical_bound(frozen, _FRAME_BYTES)
    return frozen


def _freeze_activity(kind: Any, payload: Any) -> tuple[str, MappingProxyType]:
    if type(kind) is not str or kind not in _ACTIVITY_KINDS:
        raise _ContextProtocolViolation("agent activity kind is invalid.")
    if type(payload) not in {dict, _MAPPING_PROXY_TYPE}:
        raise _ContextProtocolViolation("agent activity payload is invalid.")
    frozen = _freeze_json(payload)
    _require_mapping(frozen)
    fields = (
        ("message",)
        if kind == "status"
        else (("summary",) if kind == "reasoning_summary" else ("tool_name", "summary"))
    )
    if set(frozen) != set(fields):
        raise _ContextProtocolViolation("agent activity payload is invalid.")
    for field in fields:
        value = frozen[field]
        if type(value) is not str or not value.strip():
            raise _ContextProtocolViolation("agent activity text is invalid.")
    _require_canonical_bound(
        {"kind": kind, "payload": frozen},
        _ACTIVITY_ITEM_BYTES,
    )
    return kind, frozen


def _validate_computer_result(value: dict[str, Any], *, contract_id: str) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset(
            {
                "schema_id",
                "schema_version",
                "allowance_ordinal",
                "allowance_remaining",
                "delegation_state",
                "response",
            }
        ),
    )
    if value["schema_id"] != _COMPUTER_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("computer callback result identity is invalid.")
    ordinal, remaining, state = (
        value["allowance_ordinal"],
        value["allowance_remaining"],
        value["delegation_state"],
    )
    if type(ordinal) is not int or ordinal <= 0 or type(remaining) is not int or remaining < 0:
        raise _ContextProtocolViolation("computer callback allowance is invalid.")
    if state not in {"active", "exhausted", "expired"} or (state == "exhausted") != (
        remaining == 0
    ):
        raise _ContextProtocolViolation("computer callback delegation state is invalid.")
    response = validate_computer_execution_response_payload(
        value["response"],
        contract_id=contract_id,
    )
    response = _freeze_json(value["response"])
    frozen = MappingProxyType(
        {
            "schema_id": _COMPUTER_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "allowance_ordinal": ordinal,
            "allowance_remaining": remaining,
            "delegation_state": state,
            "response": response,
        }
    )
    _require_canonical_bound(frozen, _COMPUTER_RESULT_BYTES)
    return frozen


def _freeze_json(value: Any, *, _depth: int = 0, _active: set[int] | None = None) -> Any:
    if _depth > 128:
        raise ValueError("worker value nesting is out of bounds.")
    if value is None or type(value) in {bool, str, int}:
        if type(value) is str:
            _require_unicode_text(value, allow_empty=True)
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("worker value number is invalid.")
        return value
    if type(value) not in {dict, list, tuple, _MAPPING_PROXY_TYPE}:
        raise ValueError("worker value is not structurally JSON-compatible.")
    active = set() if _active is None else _active
    if id(value) in active:
        raise ValueError("worker value contains a cycle.")
    active.add(id(value))
    try:
        if type(value) in {dict, _MAPPING_PROXY_TYPE}:
            frozen: dict[str, Any] = {}
            for key, nested in value.items():
                if type(key) is not str or key in frozen:
                    raise ValueError("worker mapping keys are invalid.")
                frozen[key] = _freeze_json(nested, _depth=_depth + 1, _active=active)
            return MappingProxyType(frozen)
        return tuple(_freeze_json(item, _depth=_depth + 1, _active=active) for item in value)
    finally:
        active.remove(id(value))


def _require_canonical_bound(value: Any, maximum: int) -> None:
    try:
        encoded = json.dumps(
            _plain(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except TypeError, ValueError, UnicodeError, RecursionError:
        raise _ContextProtocolViolation("worker value cannot be encoded.") from None
    if not encoded or len(encoded) > maximum:
        raise _ContextProtocolViolation("worker value exceeds its bound.")


def _plain(value: Any) -> Any:
    if type(value) is _MAPPING_PROXY_TYPE or type(value) is dict:
        return {key: _plain(nested) for key, nested in value.items()}
    if type(value) in {tuple, list}:
        return [_plain(item) for item in value]
    if type(value) in {str, int, float, bool} or value is None:
        return value
    raise TypeError("worker value is not canonical JSON.")


def _require_exact_dict(value: Any, fields: frozenset[str]) -> None:
    if type(value) is not dict or set(value) != fields:
        raise _ContextProtocolViolation("worker exchange result fields are invalid.")


def _require_mapping(value: Any) -> None:
    if type(value) is not _MAPPING_PROXY_TYPE:
        raise ValueError("worker value must be an immutable mapping.")


def _require_digest(value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError("worker binding digest is invalid.")
    return value


def _require_memory_mode(value: Any) -> str:
    if value not in {"disabled", "bound"} or type(value) is not str:
        raise ValueError("worker Memory mode is invalid.")
    return value


def _require_nonempty_text(value: Any) -> str:
    text = _require_unicode_text(value, allow_empty=False)
    if text != text.strip():
        raise ValueError("worker text must not be padded.")
    return text


def _require_unicode_text(value: Any, *, allow_empty: bool) -> str:
    if (
        type(value) is not str
        or (not allow_empty and not value)
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise _ContextProtocolViolation("worker text is invalid.")
    return value
