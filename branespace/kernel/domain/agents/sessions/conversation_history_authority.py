from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunBinding
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
    validate_scope_digest,
)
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

CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID = (
    "agent.run.conversation_context_egress_authority_scope.v2"
)
CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_VERSION = 2
CONVERSATION_HISTORY_DISCLOSURE_CLASS = "completed_conversation_text_and_selected_artifacts"

_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_authority_scope",
        "agent_run_binding_digest",
        "history_disclosure",
        "selection_contract",
        "artifact_selection_contract",
    )
)
_AGENT_PROVIDER_FIELDS = frozenset(("provider_id", "provider_plugin_id"))
_MODEL_AUTHORITY_FIELDS = frozenset(("schema_id", "scope", "digest"))
_HISTORY_DISCLOSURE_FIELDS = frozenset(("class",))
_SELECTION_CONTRACT_FIELDS = frozenset(("schema_id", "digest"))
_HISTORY_AUTHORITY_PROFILES = frozenset(
    {
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    }
)


class ConversationHistoryEgressAuthorityValidationError(ValueError):
    """Raised when an exact conversation-history egress scope is invalid."""


@dataclass(frozen=True)
class ConversationHistoryEgressAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_conversation_history_egress_authority_scope(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ConversationHistoryEgressAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        execution_profile: str,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_authority_scope: ModelInferenceAuthorityScope,
        agent_run_binding: AgentRunBinding,
    ) -> ConversationHistoryEgressAuthorityScope:
        if not isinstance(model_authority_scope, ModelInferenceAuthorityScope):
            raise ConversationHistoryEgressAuthorityValidationError(
                "model_authority_scope must be a ModelInferenceAuthorityScope."
            )
        if not isinstance(agent_run_binding, AgentRunBinding):
            raise ConversationHistoryEgressAuthorityValidationError(
                "agent_run_binding must be an AgentRunBinding."
            )
        _require_history_execution_profile(execution_profile)
        binding_payload = agent_run_binding.payload
        if (
            binding_payload["execution_profile"] != execution_profile
            or binding_payload["agent_provider"]["provider_id"] != agent_provider_id
            or binding_payload["agent_provider"]["provider_plugin_id"] != agent_provider_plugin_id
            or binding_payload["model_authority_scope_digest"] != model_authority_scope.digest
        ):
            raise ConversationHistoryEgressAuthorityValidationError(
                "conversation-history authority does not match the Agent Run binding."
            )
        return cls(
            {
                "schema_version": (CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_VERSION),
                "execution_profile": execution_profile,
                "agent_provider": {
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                },
                "model_authority_scope": {
                    "schema_id": model_authority_scope.schema_id,
                    "scope": model_authority_scope.payload,
                    "digest": model_authority_scope.digest,
                },
                "agent_run_binding_digest": agent_run_binding.digest,
                "history_disclosure": {
                    "class": CONVERSATION_HISTORY_DISCLOSURE_CLASS,
                },
                "selection_contract": {
                    "schema_id": AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                    "digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
                },
                "artifact_selection_contract": {
                    "schema_id": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
                    "digest": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
                },
            }
        )

    @property
    def schema_id(self) -> str:
        return CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return conversation_history_egress_authority_scope_digest(self)


def validate_conversation_history_egress_authority_scope(
    payload: Any,
) -> Mapping[str, Any]:
    scope = _json_object(payload, "conversation-history egress authority scope")
    _require_exact_fields(scope, _SCOPE_FIELDS, "conversation-history egress authority scope")
    if (
        type(scope["schema_version"]) is not int
        or scope["schema_version"] != CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_VERSION
    ):
        raise ConversationHistoryEgressAuthorityValidationError("schema_version is unsupported.")
    _require_history_execution_profile(scope["execution_profile"])

    agent_provider = _json_object(scope["agent_provider"], "agent_provider")
    _require_exact_fields(agent_provider, _AGENT_PROVIDER_FIELDS, "agent_provider")
    _require_text(agent_provider["provider_id"], "agent_provider provider_id")
    _require_text(
        agent_provider["provider_plugin_id"],
        "agent_provider provider_plugin_id",
    )

    nested_model = _json_object(scope["model_authority_scope"], "model_authority_scope")
    _require_exact_fields(
        nested_model,
        _MODEL_AUTHORITY_FIELDS,
        "model_authority_scope",
    )
    if nested_model["schema_id"] != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID:
        raise ConversationHistoryEgressAuthorityValidationError(
            "model_authority_scope schema_id is unsupported."
        )
    try:
        model_scope = ModelInferenceAuthorityScope.from_payload(nested_model["scope"])
        nested_digest = validate_scope_digest(nested_model["digest"])
    except (ModelInferenceAuthorityValidationError, ValueError) as exc:
        raise ConversationHistoryEgressAuthorityValidationError(
            "model_authority_scope is invalid."
        ) from exc
    if nested_digest != model_scope.digest:
        raise ConversationHistoryEgressAuthorityValidationError(
            "model_authority_scope digest does not match its scope."
        )

    validate_scope_digest(scope["agent_run_binding_digest"])

    disclosure = _json_object(scope["history_disclosure"], "history_disclosure")
    _require_exact_fields(
        disclosure,
        _HISTORY_DISCLOSURE_FIELDS,
        "history_disclosure",
    )
    if disclosure["class"] != CONVERSATION_HISTORY_DISCLOSURE_CLASS:
        raise ConversationHistoryEgressAuthorityValidationError(
            "history disclosure class is unsupported."
        )
    selection_contract = _json_object(
        scope["selection_contract"],
        "selection_contract",
    )
    _require_exact_fields(
        selection_contract,
        _SELECTION_CONTRACT_FIELDS,
        "selection_contract",
    )
    if selection_contract["schema_id"] != AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID:
        raise ConversationHistoryEgressAuthorityValidationError(
            "history selection schema is unsupported."
        )
    if selection_contract["digest"] != AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST:
        raise ConversationHistoryEgressAuthorityValidationError(
            "history hard-limit contract digest is unsupported."
        )
    artifact_selection_contract = _json_object(
        scope["artifact_selection_contract"],
        "artifact_selection_contract",
    )
    _require_exact_fields(
        artifact_selection_contract,
        _SELECTION_CONTRACT_FIELDS,
        "artifact_selection_contract",
    )
    if (
        artifact_selection_contract["schema_id"]
        != AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID
    ):
        raise ConversationHistoryEgressAuthorityValidationError(
            "artifact selection schema is unsupported."
        )
    if (
        artifact_selection_contract["digest"]
        != AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST
    ):
        raise ConversationHistoryEgressAuthorityValidationError(
            "artifact selection hard-limit contract digest is unsupported."
        )

    return freeze_json_like(scope)


def conversation_history_egress_authority_scope_digest(
    scope: ConversationHistoryEgressAuthorityScope,
) -> str:
    if not isinstance(scope, ConversationHistoryEgressAuthorityScope):
        raise ConversationHistoryEgressAuthorityValidationError(
            "scope must be a ConversationHistoryEgressAuthorityScope."
        )
    return scoped_authority_scope_digest(scope.payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ConversationHistoryEgressAuthorityValidationError(
            f"{field_name} must be a JSON object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ConversationHistoryEgressAuthorityValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ConversationHistoryEgressAuthorityValidationError(
            f"{field_name} must be a JSON object."
        )
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise ConversationHistoryEgressAuthorityValidationError(f"{field_name} fields are invalid.")


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ConversationHistoryEgressAuthorityValidationError(
            f"{field_name} must be non-empty unpadded text."
        )
    return value


def _require_history_execution_profile(value: Any) -> str:
    execution_profile = _require_text(value, "execution_profile")
    if execution_profile not in _HISTORY_AUTHORITY_PROFILES:
        raise ConversationHistoryEgressAuthorityValidationError(
            "execution_profile is not a supported conversation-history profile."
        )
    return execution_profile
