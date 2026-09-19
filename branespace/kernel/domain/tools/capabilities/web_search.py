from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

WEB_SEARCH_CAPABILITY_NAME = "web.search"
WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
WEB_SEARCH_CONTRACT_ID = "web.search.v1"
WEB_SEARCH_CONTRACT_DIGEST = (
    "sha256:9e8298d087b08ca3f51e9a92ded965a5bdf2d4db119a26051c902740246a9f4f"
)
WEB_SEARCH_SEMANTIC_PROFILE_ID = "web.search.semantics.v1"
WEB_SEARCH_REQUEST_SCHEMA_ID = "web.search.request.v1"
WEB_SEARCH_RESPONSE_SCHEMA_ID = "web.search.response.v1"
WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID = "web.search.authority_scope.v1"
WEB_SEARCH_SCHEMA_VERSION = 1
WEB_SEARCH_REQUIRED_RISK_CLASS = RiskClass.HIGH

WEB_SEARCH_MAX_QUERY_CHARACTERS = 32_768
WEB_SEARCH_MAX_QUERY_UTF8_BYTES = 131_072
WEB_SEARCH_MAX_MODEL_ID_CHARACTERS = 255
WEB_SEARCH_MAX_SOURCES = 8
WEB_SEARCH_MAX_ANSWER_CHARACTERS = 65_536
WEB_SEARCH_MAX_ANSWER_UTF8_BYTES = 262_144
WEB_SEARCH_MAX_SOURCE_URL_BYTES = 2_048
WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS = 512
WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES = 2_048

_REQUEST_FIELDS = frozenset(("schema_version", "query", "model", "search", "metadata"))
_REQUEST_REQUIRED_FIELDS = frozenset(("schema_version", "query", "model", "search"))
_MODEL_FIELDS = frozenset(("requested_model_id",))
_SEARCH_FIELDS = frozenset(("max_sources",))
_RESPONSE_FIELDS = frozenset(("schema_version", "answer", "sources", "provider_trace"))
_SOURCE_FIELDS = frozenset(("url", "title"))
_PROVIDER_TRACE_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "request_schema", "response_schema")
)


class WebSearchContractValidationError(ValueError):
    """Raised when web.search payload data violates the closed v1 contract."""


@dataclass(frozen=True, slots=True, repr=False)
class WebSearchRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_web_search_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> WebSearchRequest:
        return cls(payload)

    @property
    def query(self) -> str:
        return self.payload["query"]

    @property
    def max_sources(self) -> int:
        return self.payload["search"]["max_sources"]

    @property
    def requested_model_id(self) -> str:
        return self.payload["model"]["requested_model_id"]


@dataclass(frozen=True, slots=True, repr=False)
class WebSearchResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_web_search_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> WebSearchResponse:
        return cls(payload)

    @property
    def answer(self) -> str:
        return self.payload["answer"]

    @property
    def sources(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["sources"])


def validate_web_search_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "web search request")
    _require_allowed_and_required_fields(
        value,
        allowed=_REQUEST_FIELDS,
        required=_REQUEST_REQUIRED_FIELDS,
        field_name="web search request",
    )
    _require_schema_version(value["schema_version"], "web search request")
    _bounded_text(
        value["query"],
        "web search query",
        maximum_characters=WEB_SEARCH_MAX_QUERY_CHARACTERS,
        maximum_utf8_bytes=WEB_SEARCH_MAX_QUERY_UTF8_BYTES,
    )
    _validate_model(value["model"])
    _validate_search(value["search"])
    if "metadata" in value:
        _require_empty_object(value["metadata"], "web search request metadata")
    return freeze_json_like(value)


def validate_web_search_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "web search response")
    _require_exact_fields(value, _RESPONSE_FIELDS, "web search response")
    _require_schema_version(value["schema_version"], "web search response")
    _bounded_text(
        value["answer"],
        "web search response answer",
        maximum_characters=WEB_SEARCH_MAX_ANSWER_CHARACTERS,
        maximum_utf8_bytes=WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    )
    _validate_sources(value["sources"])
    _validate_provider_trace(value["provider_trace"])
    return freeze_json_like(value)


def validate_web_search_response_for_request(
    request: WebSearchRequest,
    response: WebSearchResponse,
) -> None:
    if type(request) is not WebSearchRequest:
        raise WebSearchContractValidationError("request must be a WebSearchRequest.")
    if type(response) is not WebSearchResponse:
        raise WebSearchContractValidationError("response must be a WebSearchResponse.")
    if len(response.sources) > request.max_sources:
        raise WebSearchContractValidationError(
            "web search response exceeds the requested source limit."
        )


def normalize_web_search_source_url(value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise WebSearchContractValidationError("web search source URL is invalid.")
    try:
        encoded = value.encode("ascii", errors="strict")
    except UnicodeEncodeError:
        raise WebSearchContractValidationError("web search source URL is invalid.") from None
    if len(encoded) > WEB_SEARCH_MAX_SOURCE_URL_BYTES or any(
        character.isspace() or ord(character) < 0x20 for character in value
    ):
        raise WebSearchContractValidationError("web search source URL is invalid.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise WebSearchContractValidationError("web search source URL is invalid.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise WebSearchContractValidationError("web search source URL is invalid.")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    default_port = (parsed.scheme == "http" and port == 80) or (
        parsed.scheme == "https" and port == 443
    )
    netloc = host if port is None or default_port else f"{host}:{port}"
    normalized = urlunsplit(
        SplitResult(parsed.scheme, netloc, parsed.path or "/", parsed.query, "")
    )
    return normalized


def _validate_sources(value: Any) -> None:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or not 1 <= len(value) <= WEB_SEARCH_MAX_SOURCES
    ):
        raise WebSearchContractValidationError(
            "web search response sources must be a non-empty bounded array."
        )
    seen_urls: set[str] = set()
    for source in value:
        item = _json_object(source, "web search response source")
        _require_exact_fields(item, _SOURCE_FIELDS, "web search response source")
        normalized_url = normalize_web_search_source_url(item["url"])
        if item["url"] != normalized_url:
            raise WebSearchContractValidationError(
                "web search response source URL is not normalized."
            )
        if normalized_url in seen_urls:
            raise WebSearchContractValidationError(
                "web search response source URLs must be unique."
            )
        seen_urls.add(normalized_url)
        _bounded_unpadded_text(
            item["title"],
            "web search response source title",
            maximum_characters=WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
            maximum_utf8_bytes=WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
        )


def _validate_model(value: Any) -> None:
    model = _json_object(value, "web search request model")
    _require_exact_fields(model, _MODEL_FIELDS, "web search request model")
    _bounded_unpadded_text(
        model["requested_model_id"],
        "web search request model requested_model_id",
        maximum_characters=WEB_SEARCH_MAX_MODEL_ID_CHARACTERS,
        maximum_utf8_bytes=WEB_SEARCH_MAX_MODEL_ID_CHARACTERS * 4,
    )


def _validate_search(value: Any) -> None:
    search = _json_object(value, "web search request search")
    _require_exact_fields(search, _SEARCH_FIELDS, "web search request search")
    max_sources = search["max_sources"]
    if type(max_sources) is not int or not 1 <= max_sources <= WEB_SEARCH_MAX_SOURCES:
        raise WebSearchContractValidationError("web search request max_sources is invalid.")


def _validate_provider_trace(value: Any) -> None:
    trace = _json_object(value, "web search provider trace")
    _require_exact_fields(trace, _PROVIDER_TRACE_FIELDS, "web search provider trace")
    _bounded_unpadded_text(
        trace["provider_id"],
        "web search provider trace provider_id",
        maximum_characters=255,
        maximum_utf8_bytes=1_020,
    )
    _bounded_unpadded_text(
        trace["provider_plugin_id"],
        "web search provider trace provider_plugin_id",
        maximum_characters=255,
        maximum_utf8_bytes=1_020,
    )
    if trace["request_schema"] != WEB_SEARCH_REQUEST_SCHEMA_ID:
        raise WebSearchContractValidationError(
            "web search provider trace request schema is invalid."
        )
    if trace["response_schema"] != WEB_SEARCH_RESPONSE_SCHEMA_ID:
        raise WebSearchContractValidationError(
            "web search provider trace response schema is invalid."
        )


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise WebSearchContractValidationError(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise WebSearchContractValidationError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise WebSearchContractValidationError(f"{field_name} must be an object.")
    return compatible


def _require_allowed_and_required_fields(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    required: frozenset[str],
    field_name: str,
) -> None:
    fields = frozenset(value)
    if fields - allowed or required - fields:
        raise WebSearchContractValidationError(f"{field_name} fields are invalid.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if frozenset(value) != expected:
        raise WebSearchContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, field_name: str) -> None:
    if type(value) is not int or value != WEB_SEARCH_SCHEMA_VERSION:
        raise WebSearchContractValidationError(f"{field_name} schema version is unsupported.")


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise WebSearchContractValidationError(f"{field_name} must be an empty object.")


def _bounded_text(
    value: Any,
    field_name: str,
    *,
    maximum_characters: int,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value:
        raise WebSearchContractValidationError(f"{field_name} must be a non-empty string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise WebSearchContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if len(value) > maximum_characters or len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise WebSearchContractValidationError(f"{field_name} is too long.")
    return value


def _bounded_unpadded_text(
    value: Any,
    field_name: str,
    *,
    maximum_characters: int,
    maximum_utf8_bytes: int,
) -> str:
    text = _bounded_text(
        value,
        field_name,
        maximum_characters=maximum_characters,
        maximum_utf8_bytes=maximum_utf8_bytes,
    )
    if not is_capability_contract_unpadded(text):
        raise WebSearchContractValidationError(f"{field_name} must be unpadded.")
    return text


__all__ = (
    "WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID",
    "WEB_SEARCH_CAPABILITY_NAME",
    "WEB_SEARCH_CONTRACT_DIGEST",
    "WEB_SEARCH_CONTRACT_ID",
    "WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID",
    "WEB_SEARCH_MAX_ANSWER_CHARACTERS",
    "WEB_SEARCH_MAX_ANSWER_UTF8_BYTES",
    "WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS",
    "WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES",
    "WEB_SEARCH_MAX_SOURCE_URL_BYTES",
    "WEB_SEARCH_MAX_SOURCES",
    "WEB_SEARCH_REQUEST_SCHEMA_ID",
    "WEB_SEARCH_REQUIRED_RISK_CLASS",
    "WEB_SEARCH_RESPONSE_SCHEMA_ID",
    "WEB_SEARCH_SEMANTIC_PROFILE_ID",
    "WebSearchContractValidationError",
    "WebSearchRequest",
    "WebSearchResponse",
    "normalize_web_search_source_url",
    "validate_web_search_request_payload",
    "validate_web_search_response_for_request",
    "validate_web_search_response_payload",
)
