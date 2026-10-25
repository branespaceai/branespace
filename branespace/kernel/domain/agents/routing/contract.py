"""ADR-171 portable routing values; selection grants no execution authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES,
    MAX_CONTEXTUAL_ARTIFACT_BYTES,
    MAX_CONTEXTUAL_ARTIFACTS,
    MAX_CONTEXTUAL_MEDIA_TYPE_BYTES,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

PROFILE_ROUTING_CAPABILITY_NAME = "profile.route"
PROFILE_ROUTING_CONTRACT_ID = "profile.route.v1"
PROFILE_ROUTING_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
PROFILE_ROUTING_CONTRACT_DIGEST = (
    "sha256:64186cd53a90858f76fa3c2f4c8708ee9d90b88f3070af8b327f589ece2ca7a3"
)
PROFILE_ROUTING_SEMANTIC_PROFILE_ID = "profile.route.semantics.v1"
PROFILE_ROUTING_REQUEST_SCHEMA_ID = "profile.route.request.v1"
PROFILE_ROUTING_RESPONSE_SCHEMA_ID = "profile.route.response.v1"
PROFILE_ROUTING_SCHEMA_VERSION = 1
PROFILE_ROUTING_REQUIRED_RISK_CLASS = RiskClass.HIGH
PROFILE_ROUTING_MAX_TASK_UTF8_BYTES = 262_144
PROFILE_ROUTING_MAX_CANDIDATES = 32
PROFILE_ROUTING_MAX_ALIAS_CHARACTERS = 64
PROFILE_ROUTING_MAX_ALIAS_UTF8_BYTES = 64
PROFILE_ROUTING_MAX_LABEL_UTF8_BYTES = 128
PROFILE_ROUTING_MAX_DESCRIPTION_UTF8_BYTES = 4_096
PROFILE_ROUTING_MAX_ATTACHMENTS = MAX_CONTEXTUAL_ARTIFACTS
PROFILE_ROUTING_MAX_ATTACHMENT_BYTES = MAX_CONTEXTUAL_ARTIFACT_BYTES
PROFILE_ROUTING_MAX_ATTACHMENT_AGGREGATE_BYTES = MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES
PROFILE_ROUTING_MAX_MEDIA_TYPE_UTF8_BYTES = MAX_CONTEXTUAL_MEDIA_TYPE_BYTES

_REQUEST_FIELDS = frozenset(
    (
        "schema_version",
        "task_text",
        "history_handle",
        "task_handle",
        "candidates",
        "attachments",
        "previous_alias",
    )
)
_RESPONSE_FIELDS = frozenset(("schema_version", "outcome", "target_alias"))
_CANDIDATE_FIELDS = frozenset(("alias", "label", "description"))
_ATTACHMENT_FIELDS = frozenset(("media_type", "size_bytes"))


class ProfileRoutingContractValidationError(ValueError):
    """A closed routing value is invalid; errors contain no request material."""


@dataclass(frozen=True, slots=True, repr=False)
class ProfileRoutingRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_profile_routing_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ProfileRoutingRequest:
        return cls(payload)

    @property
    def task_text(self) -> str:
        return self.payload["task_text"]

    @property
    def history_handle(self) -> str:
        return self.payload["history_handle"]

    @property
    def task_handle(self) -> str:
        return self.payload["task_handle"]

    @property
    def candidates(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["candidates"])

    @property
    def attachments(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self.payload["attachments"])

    @property
    def previous_alias(self) -> str:
        return self.payload["previous_alias"]


@dataclass(frozen=True, slots=True, repr=False)
class ProfileRoutingResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_profile_routing_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ProfileRoutingResponse:
        return cls(payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]

    @property
    def target_alias(self) -> str:
        return self.payload["target_alias"]


def validate_profile_routing_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _object(payload)
    _fields(value, _REQUEST_FIELDS)
    _version(value["schema_version"])
    task = _text(value["task_text"], PROFILE_ROUTING_MAX_TASK_UTF8_BYTES, empty=True)
    for name in ("history_handle", "task_handle"):
        _text(value[name], 128, unpadded=True)
    if value["history_handle"] == value["task_handle"]:
        raise ProfileRoutingContractValidationError("routing handles must be distinct.")
    candidates = value["candidates"]
    if type(candidates) is not list or not 1 <= len(candidates) <= PROFILE_ROUTING_MAX_CANDIDATES:
        raise ProfileRoutingContractValidationError("profile routing candidates are invalid.")
    aliases = set()
    for candidate in candidates:
        _fields(candidate, _CANDIDATE_FIELDS)
        alias = validate_profile_routing_alias(candidate["alias"])
        if alias in aliases:
            raise ProfileRoutingContractValidationError("profile routing aliases must be unique.")
        aliases.add(alias)
        _text(candidate["label"], PROFILE_ROUTING_MAX_LABEL_UTF8_BYTES, unpadded=True)
        _text(candidate["description"], PROFILE_ROUTING_MAX_DESCRIPTION_UTF8_BYTES, empty=True)
    attachments = value["attachments"]
    if type(attachments) is not list or len(attachments) > PROFILE_ROUTING_MAX_ATTACHMENTS:
        raise ProfileRoutingContractValidationError("profile routing attachments are invalid.")
    aggregate = 0
    for attachment in attachments:
        _fields(attachment, _ATTACHMENT_FIELDS)
        _text(attachment["media_type"], PROFILE_ROUTING_MAX_MEDIA_TYPE_UTF8_BYTES)
        size = attachment["size_bytes"]
        if type(size) is not int or not 0 <= size <= PROFILE_ROUTING_MAX_ATTACHMENT_BYTES:
            raise ProfileRoutingContractValidationError(
                "profile routing attachment size is invalid."
            )
        aggregate += size
    if aggregate > PROFILE_ROUTING_MAX_ATTACHMENT_AGGREGATE_BYTES:
        raise ProfileRoutingContractValidationError(
            "profile routing attachment total is too large."
        )
    if not task.strip() and not attachments:
        raise ProfileRoutingContractValidationError("profile routing task is empty.")
    previous = value["previous_alias"]
    if previous != "":
        validate_profile_routing_alias(previous)
        if previous not in aliases:
            raise ProfileRoutingContractValidationError(
                "profile routing previous alias is invalid."
            )
    return freeze_json_like(value)


def validate_profile_routing_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _object(payload)
    _fields(value, _RESPONSE_FIELDS)
    _version(value["schema_version"])
    if value["outcome"] == "selected":
        validate_profile_routing_alias(value["target_alias"])
    elif value["outcome"] == "uncertain":
        if value["target_alias"] != "":
            raise ProfileRoutingContractValidationError(
                "uncertain routing must not select a target."
            )
    else:
        raise ProfileRoutingContractValidationError("profile routing outcome is invalid.")
    return freeze_json_like(value)


def validate_profile_routing_response_for_request(
    request: ProfileRoutingRequest, response: ProfileRoutingResponse
) -> None:
    if type(request) is not ProfileRoutingRequest or type(response) is not ProfileRoutingResponse:
        raise ProfileRoutingContractValidationError(
            "profile routing request or response is invalid."
        )
    # Re-materialize at the boundary: nominal frozen DTO identity is not authority.
    request_payload = validate_profile_routing_request_payload(request.payload)
    response_payload = validate_profile_routing_response_payload(response.payload)
    if response_payload["outcome"] == "selected" and response_payload["target_alias"] not in {
        candidate["alias"] for candidate in request_payload["candidates"]
    }:
        raise ProfileRoutingContractValidationError("profile routing target is not a candidate.")


def validate_profile_routing_alias(value: Any) -> str:
    return _text(value, PROFILE_ROUTING_MAX_ALIAS_UTF8_BYTES, unpadded=True)


def validate_profile_routing_classifier_prompt(value: Any) -> str:
    if type(value) is not str:
        raise ProfileRoutingContractValidationError("routing instructions must be text.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ProfileRoutingContractValidationError(
            "routing instructions must be Unicode."
        ) from None
    text = value
    if not text.strip():
        raise ProfileRoutingContractValidationError("profile routing classifier prompt is empty.")
    return text


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ProfileRoutingContractValidationError("profile routing value must be an object.")
    try:
        result = to_json_compatible(value)
    except JsonValueValidationError:
        raise ProfileRoutingContractValidationError(
            "profile routing value is not closed JSON."
        ) from None
    return result


def _fields(value: Any, expected: frozenset[str]) -> None:
    if type(value) is not dict or set(value) != expected:
        raise ProfileRoutingContractValidationError("profile routing fields are invalid.")


def _version(value: Any) -> None:
    if type(value) is not int or value != PROFILE_ROUTING_SCHEMA_VERSION:
        raise ProfileRoutingContractValidationError("profile routing version is invalid.")


def _text(value: Any, maximum: int, *, empty: bool = False, unpadded: bool = False) -> str:
    if type(value) is not str or (not empty and not value) or len(value) > maximum:
        raise ProfileRoutingContractValidationError("profile routing text is invalid.")
    try:
        size = len(value.encode("utf-8", errors="strict"))
    except UnicodeEncodeError:
        raise ProfileRoutingContractValidationError("profile routing text is invalid.") from None
    if size > maximum or (unpadded and not is_capability_contract_unpadded(value)):
        raise ProfileRoutingContractValidationError("profile routing text is invalid.")
    return value
