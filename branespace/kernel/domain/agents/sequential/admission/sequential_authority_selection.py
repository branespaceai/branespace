"""Content-free preflight binding for tool-capable sequential authority."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.governance.scoped_permissions import validate_scope_digest
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID = "agent.run.sequential.authority_selection.v1"
SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_DIGEST_PROTOCOL = (
    "agent.run.sequential.authority_selection_digest.v1"
)

_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
)
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_provider",
        "model_authority_scope",
        "image_generation_binding",
        "web_search_binding",
    }
)
_PROVIDER_FIELDS = frozenset({"provider_id", "provider_plugin_id"})
_MODEL_PROVIDER_FIELDS = _PROVIDER_FIELDS | {"model_id"}
_MODEL_AUTHORITY_FIELDS = frozenset({"schema_id", "scope", "digest"})


class SequentialAgentRunAuthoritySelectionValidationError(ValueError):
    """Raised when a v2 authority preflight selection is not exact."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentRunAuthoritySelection:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_agent_run_authority_selection(self.payload),
        )

    @property
    def digest(self) -> str:
        return sequential_agent_run_authority_selection_digest(self)

    @property
    def execution_profile(self) -> str:
        return self.payload["execution_profile"]

    @property
    def model_authority_scope(self) -> ModelInferenceAuthorityScope:
        return ModelInferenceAuthorityScope.from_payload(
            self.payload["model_authority_scope"]["scope"]
        )


def validate_sequential_agent_run_authority_selection(payload: Any) -> Mapping[str, Any]:
    try:
        value = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "sequential authority selection must be JSON-compatible."
        ) from exc
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "sequential authority selection fields are not exact."
        )
    if (
        value["schema_id"] != SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["execution_profile"] not in _PROFILES
    ):
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "sequential authority selection identity is invalid."
        )
    agent = _object(value["agent_provider"], "agent_provider", _PROVIDER_FIELDS)
    model = _object(value["model_provider"], "model_provider", _MODEL_PROVIDER_FIELDS)
    for field_value in (*agent.values(), *model.values()):
        _text(field_value)

    nested = _object(
        value["model_authority_scope"],
        "model_authority_scope",
        _MODEL_AUTHORITY_FIELDS,
    )
    if nested["schema_id"] != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "model authority schema is invalid."
        )
    try:
        authority = ModelInferenceAuthorityScope.from_payload(nested["scope"])
        digest = validate_scope_digest(nested["digest"])
    except (ModelInferenceAuthorityValidationError, ValueError) as exc:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "model authority scope is invalid."
        ) from exc
    authority_payload = authority.payload
    if (
        digest != authority.digest
        or authority_payload["provider"]["provider_id"] != model["provider_id"]
        or authority_payload["provider"]["provider_plugin_id"] != model["provider_plugin_id"]
        or authority_payload["model"]["model_id"] != model["model_id"]
    ):
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "model authority scope does not match the selected model."
        )

    image = _optional_binding(
        value["image_generation_binding"],
        schema_id=SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    )
    web = _optional_binding(
        value["web_search_binding"],
        schema_id=SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    )
    value["image_generation_binding"] = None if image is None else dict(image.payload)
    value["web_search_binding"] = None if web is None else dict(web.payload)
    return freeze_json_like(value)


def sequential_agent_run_authority_selection_digest(
    selection: SequentialAgentRunAuthoritySelection | Mapping[str, Any],
) -> str:
    payload = (
        selection.payload
        if isinstance(selection, SequentialAgentRunAuthoritySelection)
        else selection
    )
    exact = validate_sequential_agent_run_authority_selection(payload)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_DIGEST_PROTOCOL,
        "selection": exact,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _object(value: Any, name: str, fields: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise SequentialAgentRunAuthoritySelectionValidationError(f"{name} is invalid.")
    return value


def _text(value: Any) -> None:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > 1_020
    ):
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "sequential authority selection text is invalid."
        )


def _optional_binding(value: Any, *, schema_id: str) -> SequentialNativeToolBinding | None:
    if value is None:
        return None
    try:
        binding = SequentialNativeToolBinding(value)
    except ValueError as exc:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "native-tool authority binding is invalid."
        ) from exc
    if binding.payload["schema_id"] != schema_id:
        raise SequentialAgentRunAuthoritySelectionValidationError(
            "native-tool authority binding role is invalid."
        )
    return binding


__all__ = (
    "SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_DIGEST_PROTOCOL",
    "SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID",
    "SequentialAgentRunAuthoritySelection",
    "SequentialAgentRunAuthoritySelectionValidationError",
    "sequential_agent_run_authority_selection_digest",
    "validate_sequential_agent_run_authority_selection",
)
