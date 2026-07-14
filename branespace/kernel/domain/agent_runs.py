from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.branes import (
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
    validate_relation_participants,
)
from branespace.kernel.domain.events import EventValidationError, validate_payload
from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
    validate_scope_digest,
)

AGENT_RUN_CAPABILITY_NAME = "agent.run"
AGENT_RUN_EXECUTION_PROFILE = "agent.run.single_move.model_only.v1"
AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE = AGENT_RUN_EXECUTION_PROFILE

AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.authority_scope.v1"
AGENT_RUN_BINDING_SCHEMA_ID = "agent.run.binding.v1"
AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID = "agent.run.runtime_requirement.v1"
AGENT_RUN_REQUEST_SCHEMA_ID = "agent.run.request.v1"
AGENT_RUN_PROVIDER_RESULT_SCHEMA_ID = "agent.run.provider_result.v1"
AGENT_RUN_RESPONSE_SCHEMA_ID = "agent.run.response.v1"
AGENT_RUN_JOB_METADATA_SCHEMA_ID = "agent.run.job_metadata.v1"
AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID = "agent.run.job_metadata.v2"
AGENT_RUN_MOVE_METADATA_SCHEMA_ID = "agent.run.move_metadata.v1"
AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID = "agent.run.model_inference_intent.v1"
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID = "agent.run.model_inference_intent.v2"
AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID = "agent.run.failure_closure.v1"
AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID = "agent.run.failure_closure.v2"
AGENT_RUN_INITIATOR_SCHEMA_ID = "agent.run.initiator.v1"

AGENT_RUN_SCHEMA_VERSION = 1
AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
AGENT_RUN_BINDING_SCHEMA_VERSION = 1
AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_REQUEST_SCHEMA_VERSION = 1
AGENT_RUN_PROVIDER_RESULT_SCHEMA_VERSION = 1
AGENT_RUN_RESPONSE_SCHEMA_VERSION = 1
AGENT_RUN_JOB_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION = 2
AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION = 1
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION = 2
AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION = 1
AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION = 2
AGENT_RUN_INITIATOR_SCHEMA_VERSION = 1

AGENT_RUN_JOB_TYPE = "agent.run.v1"
AGENT_RUN_MOVE_TYPE = "agent.run.model_inference.v1"
AGENT_RUN_AGENT_PROVIDER_ROLE = "agent.run.agent_provider"
AGENT_RUN_MODEL_PROVIDER_ROLE = "agent.run.model_provider"
AGENT_RUN_EVENT_SOURCE = "kernel.agent.runtime"
AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE = "kernel.agent.move.model_inference.intent_recorded"
AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE = "kernel.agent.run.failure_closed"
AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE = "core.move.attempted_model_inference"
AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION = 1

# Source-catalog and generic-boundary integrations use these contract identity names.
AGENT_RUN_FAILURE_CLOSED_EVENT_TYPE = AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
AGENT_RUN_MODEL_INFERENCE_INTENT_RECORDED_EVENT_TYPE = AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
CORE_MOVE_ATTEMPTED_MODEL_INFERENCE_RELATION_TYPE = AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE

AGENT_RUN_INVOKE_COMMAND = "kernel.agent_runs.invoke"
AGENT_RUN_AUTHORITY_GRANT_COMMAND = "kernel.agent_runs.authority.grant"
AGENT_RUN_AUTHORITY_REVOKE_COMMAND = "kernel.agent_runs.authority.revoke"
AGENT_RUN_ALLOWED_COMMAND_ORIGIN = "local.cli"
AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN = "local.http"

AGENT_RUN_PLUGIN_INITIATOR_KIND = "plugin"
AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND = "local_operator"
AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE = "scoped_grant"
AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE = "direct_command"
AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"

AGENT_RUN_RISK_CLASS = "high"
AGENT_RUN_AGENT_PROVIDER_CLASS = "in_process_strategy"
AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS = "none"
AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS = 1
AGENT_RUN_LIFECYCLE_INVALID_REASON = "agent_lifecycle_invalid"
AGENT_RUN_OUTCOME_UNKNOWN = "outcome_unknown"
AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON = "agent_handler_outcome_invalid"

AGENT_RUN_FAILURE_REASON_PRECEDENCE = (
    "bound_model_cardinality_violated",
    "bound_model_not_attempted",
    "bound_model_authority_denied",
    "bound_model_request_invalid",
    "bound_model_unavailable",
    "bound_model_provenance_invalid",
    "bound_model_response_invalid",
    "bound_model_failed",
    "agent_authority_denied",
    "agent_provider_failed",
    "agent_provider_result_invalid",
    "agent_terminal_provenance_failed",
    "agent_terminalization_failed",
)
AGENT_RUN_FAILURE_REASON_CODES = frozenset(AGENT_RUN_FAILURE_REASON_PRECEDENCE)
AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES = frozenset(
    {
        "succeeded",
        "authority_denied",
        "request_invalid",
        "unavailable",
        "provenance_invalid",
        "response_invalid",
        "failed",
        AGENT_RUN_OUTCOME_UNKNOWN,
    }
)

AGENT_RUN_REQUEST_FIELDS = frozenset(("schema_version", "goal", "metadata"))
AGENT_RUN_PROVIDER_RESULT_FIELDS = frozenset(("schema_version", "output"))
AGENT_RUN_RESPONSE_FIELDS = frozenset(("schema_version", "job_id", "run_id", "move_id", "output"))
AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider_id",
        "provider_plugin_id",
        "execution_profile",
        "required_model_role",
        "required_capability",
        "accepted_bound_model_callback_attempts",
    )
)
AGENT_RUN_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_provider",
        "selected_model_id",
        "model_authority_scope_digest",
        "runtime_requirement_digest",
    )
)
AGENT_RUN_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "agent_provider",
        "execution_profile",
        "model_authority_scope",
        "binding_digest",
    )
)
AGENT_RUN_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "caller_plugin_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_JOB_METADATA_V2_FIELDS = frozenset(
    (AGENT_RUN_JOB_METADATA_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)
AGENT_RUN_MOVE_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "caller_plugin_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "model_authority_scope_schema_id",
        "model_authority_scope_digest",
        "request_schema_id",
        "response_schema_id",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MODEL_INFERENCE_INTENT_V2_FIELDS = frozenset(
    (AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)
AGENT_RUN_FAILURE_CLOSURE_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "caller_plugin_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_digest",
        "model_authority_scope_digest",
        "failure_reason_code",
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_FAILURE_CLOSURE_V2_FIELDS = frozenset(
    (AGENT_RUN_FAILURE_CLOSURE_FIELDS - {"caller_plugin_id"}) | {"initiator"}
)

AGENT_RUN_INITIATOR_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "kind",
        "actor_id",
        "command_origin",
        "authority_mode",
        "caller_plugin_id",
    )
)

_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_AGENT_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
    )
)
_MODEL_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_AGENT_PROVIDER_AUTHORITY_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "provider_class", "direct_egress_class")
)
_NARROWED_MODEL_REQUEST_FIELDS = frozenset(("schema_version", "input", "generation", "metadata"))
_RELATION_PARTICIPANT_CONTRACT = (
    ("move", RelationTargetType.MOVE),
    ("model_inference_intent_event", RelationTargetType.EVENT),
    ("model_invocation_started_event", RelationTargetType.EVENT),
    ("model_invocation_terminal_event", RelationTargetType.EVENT),
    ("model_inference_trace_event", RelationTargetType.EVENT),
)


class AgentRunContractValidationError(ValueError):
    """Raised when ADR-116 closed contract data is invalid."""


@dataclass(frozen=True)
class AgentRunInitiator:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_initiator_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunInitiator:
        return cls(payload)

    @classmethod
    def for_plugin(cls, caller_plugin_id: str) -> AgentRunInitiator:
        return cls(
            {
                "schema_id": AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": AGENT_RUN_INITIATOR_SCHEMA_VERSION,
                "kind": AGENT_RUN_PLUGIN_INITIATOR_KIND,
                "actor_id": caller_plugin_id,
                "command_origin": AGENT_RUN_ALLOWED_COMMAND_ORIGIN,
                "authority_mode": AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE,
                "caller_plugin_id": caller_plugin_id,
            }
        )

    @classmethod
    def for_local_operator(cls, *, command_origin: str) -> AgentRunInitiator:
        return cls(
            {
                "schema_id": AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": AGENT_RUN_INITIATOR_SCHEMA_VERSION,
                "kind": AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
                "actor_id": AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
                "command_origin": command_origin,
                "authority_mode": AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE,
                "caller_plugin_id": None,
            }
        )

    @property
    def kind(self) -> str:
        return self.payload["kind"]

    @property
    def actor_id(self) -> str:
        return self.payload["actor_id"]

    @property
    def command_origin(self) -> str:
        return self.payload["command_origin"]

    @property
    def authority_mode(self) -> str:
        return self.payload["authority_mode"]

    @property
    def caller_plugin_id(self) -> str | None:
        return self.payload["caller_plugin_id"]


@dataclass(frozen=True)
class AgentRunRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunRequest:
        return cls(payload)

    @property
    def text_goals(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["goal"])


@dataclass(frozen=True)
class AgentRunProviderResult:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_provider_result_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunProviderResult:
        return cls(payload)

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


@dataclass(frozen=True)
class AgentRunResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunResponse:
        return cls(payload)

    @classmethod
    def from_result(
        cls,
        *,
        job_id: str,
        run_id: str,
        move_id: str,
        provider_result: AgentRunProviderResult,
    ) -> AgentRunResponse:
        if not isinstance(provider_result, AgentRunProviderResult):
            raise AgentRunContractValidationError(
                "provider_result must be an AgentRunProviderResult."
            )
        return cls(
            {
                "schema_version": AGENT_RUN_RESPONSE_SCHEMA_VERSION,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
                "output": provider_result.payload["output"],
            }
        )

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


@dataclass(frozen=True)
class AgentRunModelRequirementDescriptor:
    provider_id: str
    provider_plugin_id: str
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE
    required_model_role: str = AGENT_RUN_MODEL_PROVIDER_ROLE
    required_capability: str = MODEL_INFER_CAPABILITY_NAME
    accepted_bound_model_callback_attempts: int = AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS
    schema_id: str = AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID
    schema_version: int = AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        payload = validate_agent_run_runtime_requirement_payload(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "execution_profile": self.execution_profile,
                "required_model_role": self.required_model_role,
                "required_capability": self.required_capability,
                "accepted_bound_model_callback_attempts": (
                    self.accepted_bound_model_callback_attempts
                ),
            }
        )
        object.__setattr__(self, "_payload", payload)

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunModelRequirementDescriptor:
        validated = validate_agent_run_runtime_requirement_payload(payload)
        return cls(
            provider_id=validated["provider_id"],
            provider_plugin_id=validated["provider_plugin_id"],
            execution_profile=validated["execution_profile"],
            required_model_role=validated["required_model_role"],
            required_capability=validated["required_capability"],
            accepted_bound_model_callback_attempts=validated[
                "accepted_bound_model_callback_attempts"
            ],
            schema_id=validated["schema_id"],
            schema_version=validated["schema_version"],
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return agent_run_runtime_requirement_digest(self)


@dataclass(frozen=True)
class AgentRunBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_binding_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        agent_activated_manifest_digest: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_activated_manifest_digest: str,
        model_provider_class: str,
        model_data_egress_class: str,
        model_connection_type_id: str | None,
        selected_model_id: str,
        model_authority_scope_digest: str,
        runtime_requirement_digest: str,
    ) -> AgentRunBinding:
        return cls(
            {
                "schema_id": AGENT_RUN_BINDING_SCHEMA_ID,
                "schema_version": AGENT_RUN_BINDING_SCHEMA_VERSION,
                "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
                "agent_provider": {
                    "role": AGENT_RUN_AGENT_PROVIDER_ROLE,
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": agent_activated_manifest_digest,
                },
                "model_provider": {
                    "role": AGENT_RUN_MODEL_PROVIDER_ROLE,
                    "provider_id": model_provider_id,
                    "provider_plugin_id": model_provider_plugin_id,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": model_activated_manifest_digest,
                    "provider_class": model_provider_class,
                    "data_egress_class": model_data_egress_class,
                    "connection_type_id": model_connection_type_id,
                },
                "selected_model_id": selected_model_id,
                "model_authority_scope_digest": model_authority_scope_digest,
                "runtime_requirement_digest": runtime_requirement_digest,
            }
        )

    @property
    def digest(self) -> str:
        return agent_run_binding_digest(self)


@dataclass(frozen=True)
class AgentRunAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_authority_scope: ModelInferenceAuthorityScope,
        binding: AgentRunBinding,
    ) -> AgentRunAuthorityScope:
        if not isinstance(model_authority_scope, ModelInferenceAuthorityScope):
            raise AgentRunContractValidationError(
                "model_authority_scope must be a ModelInferenceAuthorityScope."
            )
        if not isinstance(binding, AgentRunBinding):
            raise AgentRunContractValidationError("binding must be an AgentRunBinding.")
        _validate_authority_matches_binding(
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            model_authority_scope=model_authority_scope,
            binding=binding,
        )
        return cls(
            {
                "schema_version": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "agent_provider": {
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
                    "direct_egress_class": AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
                },
                "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
                "model_authority_scope": model_authority_scope.payload,
                "binding_digest": binding.digest,
            }
        )

    @property
    def schema_id(self) -> str:
        return AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return agent_run_authority_scope_digest(self)


def validate_agent_run_initiator_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run initiator")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_INITIATOR_FIELDS,
        "agent run initiator",
    )
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        AGENT_RUN_INITIATOR_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_INITIATOR_SCHEMA_VERSION,
        "agent run initiator",
    )
    kind = _required_text("kind", contract_payload["kind"])
    actor_id = _required_text("actor_id", contract_payload["actor_id"])
    command_origin = _required_text("command_origin", contract_payload["command_origin"])
    authority_mode = _required_text("authority_mode", contract_payload["authority_mode"])
    caller_plugin_id = contract_payload["caller_plugin_id"]

    if kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        if (
            not isinstance(caller_plugin_id, str)
            or caller_plugin_id != actor_id
            or command_origin != AGENT_RUN_ALLOWED_COMMAND_ORIGIN
            or authority_mode != AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE
        ):
            raise AgentRunContractValidationError("plugin initiator fields are invalid.")
        _required_text("caller_plugin_id", caller_plugin_id)
    elif kind == AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
        if (
            caller_plugin_id is not None
            or actor_id != AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
            or command_origin
            not in {AGENT_RUN_ALLOWED_COMMAND_ORIGIN, AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN}
            or authority_mode != AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE
        ):
            raise AgentRunContractValidationError("local operator initiator fields are invalid.")
    else:
        raise AgentRunContractValidationError("agent run initiator kind is unsupported.")

    try:
        validate_payload(contract_payload)
    except EventValidationError as exc:
        raise AgentRunContractValidationError("agent run initiator is invalid.") from exc
    return freeze_json_like(contract_payload)


def validate_agent_run_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run request")
    _require_allowed_fields(contract_payload, AGENT_RUN_REQUEST_FIELDS, "agent run request")
    _require_required_fields(
        contract_payload,
        frozenset(("schema_version", "goal")),
        "agent run request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_REQUEST_SCHEMA_VERSION,
        "agent run request",
    )
    _validate_text_blocks(contract_payload["goal"], "agent run goal")
    if "metadata" in contract_payload:
        _require_empty_object(contract_payload["metadata"], "agent run metadata")
    return freeze_json_like(contract_payload)


def validate_agent_run_provider_result_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run provider result")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_PROVIDER_RESULT_FIELDS,
        "agent run provider result",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_PROVIDER_RESULT_SCHEMA_VERSION,
        "agent run provider result",
    )
    _validate_text_blocks(contract_payload["output"], "agent run provider output")
    return freeze_json_like(contract_payload)


def validate_agent_run_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run response")
    _require_exact_fields(contract_payload, AGENT_RUN_RESPONSE_FIELDS, "agent run response")
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_RESPONSE_SCHEMA_VERSION,
        "agent run response",
    )
    for field_name in ("job_id", "run_id", "move_id"):
        _required_text(field_name, contract_payload[field_name])
    _validate_text_blocks(contract_payload["output"], "agent run response output")
    return freeze_json_like(contract_payload)


def validate_agent_run_runtime_requirement_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run runtime requirement")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS,
        "agent run runtime requirement",
    )
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
        "agent run runtime requirement",
    )
    _required_text("provider_id", contract_payload["provider_id"])
    _required_text("provider_plugin_id", contract_payload["provider_plugin_id"])
    _require_fixed_text(
        "execution_profile",
        contract_payload["execution_profile"],
        AGENT_RUN_EXECUTION_PROFILE,
    )
    _require_fixed_text(
        "required_model_role",
        contract_payload["required_model_role"],
        AGENT_RUN_MODEL_PROVIDER_ROLE,
    )
    _require_fixed_text(
        "required_capability",
        contract_payload["required_capability"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    attempts = contract_payload["accepted_bound_model_callback_attempts"]
    if type(attempts) is not int or attempts != AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS:
        raise AgentRunContractValidationError(
            "accepted_bound_model_callback_attempts must be exactly integer 1."
        )
    return freeze_json_like(contract_payload)


def agent_run_runtime_requirement_digest(
    requirement: AgentRunModelRequirementDescriptor,
) -> str:
    if not isinstance(requirement, AgentRunModelRequirementDescriptor):
        raise AgentRunContractValidationError(
            "requirement must be an AgentRunModelRequirementDescriptor."
        )
    return _canonical_digest(requirement.payload)


def validate_agent_run_binding_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run binding")
    _require_exact_fields(contract_payload, AGENT_RUN_BINDING_FIELDS, "agent run binding")
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        AGENT_RUN_BINDING_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_BINDING_SCHEMA_VERSION,
        "agent run binding",
    )
    _require_fixed_text(
        "execution_profile",
        contract_payload["execution_profile"],
        AGENT_RUN_EXECUTION_PROFILE,
    )
    agent_provider = _validate_agent_provider_binding(contract_payload["agent_provider"])
    model_provider = _validate_model_provider_binding(contract_payload["model_provider"])
    selected_model_id = _required_text(
        "selected_model_id",
        contract_payload["selected_model_id"],
    )
    model_scope_digest = _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    _required_digest(
        "runtime_requirement_digest",
        contract_payload["runtime_requirement_digest"],
    )
    if agent_provider["provider_plugin_id"] == model_provider["provider_plugin_id"]:
        raise AgentRunContractValidationError(
            "agent and model providers must be owned by different plugins."
        )
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or model_provider["data_egress_class"] == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunContractValidationError("bound model provider must be terminal.")

    try:
        derived_model_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider["provider_id"],
            provider_plugin_id=model_provider["provider_plugin_id"],
            provider_class=model_provider["provider_class"],
            model_id=selected_model_id,
            data_egress_class=model_provider["data_egress_class"],
            connection_type_id=model_provider["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if derived_model_scope.digest != model_scope_digest:
        raise AgentRunContractValidationError(
            "model_authority_scope_digest does not match binding model metadata."
        )
    return freeze_json_like(contract_payload)


def agent_run_binding_digest(binding: AgentRunBinding) -> str:
    if not isinstance(binding, AgentRunBinding):
        raise AgentRunContractValidationError("binding must be an AgentRunBinding.")
    return _canonical_digest(binding.payload)


def validate_agent_run_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run authority scope")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_AUTHORITY_SCOPE_FIELDS,
        "agent run authority scope",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "agent run authority scope",
    )
    agent_provider = _json_object(
        contract_payload["agent_provider"],
        "agent run authority agent_provider",
    )
    _require_exact_fields(
        agent_provider,
        _AGENT_PROVIDER_AUTHORITY_FIELDS,
        "agent run authority agent_provider",
    )
    _required_text("provider_id", agent_provider["provider_id"])
    _required_text("provider_plugin_id", agent_provider["provider_plugin_id"])
    _require_fixed_text(
        "provider_class",
        agent_provider["provider_class"],
        AGENT_RUN_AGENT_PROVIDER_CLASS,
    )
    _require_fixed_text(
        "direct_egress_class",
        agent_provider["direct_egress_class"],
        AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    )
    _require_fixed_text(
        "execution_profile",
        contract_payload["execution_profile"],
        AGENT_RUN_EXECUTION_PROFILE,
    )
    try:
        ModelInferenceAuthorityScope.from_payload(contract_payload["model_authority_scope"])
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunContractValidationError(
            "model_authority_scope must be a valid model inference authority scope."
        ) from exc
    _required_digest("binding_digest", contract_payload["binding_digest"])
    return freeze_json_like(contract_payload)


def agent_run_authority_scope_digest(scope: AgentRunAuthorityScope) -> str:
    if not isinstance(scope, AgentRunAuthorityScope):
        raise AgentRunContractValidationError("scope must be an AgentRunAuthorityScope.")
    return _canonical_digest(scope.payload)


def agent_run_job_metadata_payload(
    *,
    agent_run_invocation_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_job_metadata_payload(
        {
            "schema_id": AGENT_RUN_JOB_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_JOB_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_job_metadata_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        return agent_run_job_metadata_payload(
            agent_run_invocation_id=agent_run_invocation_id,
            caller_plugin_id=initiator.caller_plugin_id,
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            binding_digest=binding_digest,
            agent_authority_scope_digest=agent_authority_scope_digest,
            payload_persisted=payload_persisted,
            response_data_persisted=response_data_persisted,
        )
    return parse_agent_run_job_metadata_payload(
        {
            "schema_id": AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
            "schema_version": AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_job_metadata_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run job metadata")
    if candidate.get("schema_id") == AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_JOB_METADATA_V2_FIELDS,
            "agent run job metadata",
            schema_id=AGENT_RUN_JOB_METADATA_V2_SCHEMA_ID,
            schema_version=AGENT_RUN_JOB_METADATA_V2_SCHEMA_VERSION,
        )
        _validate_required_text_fields(
            contract_payload,
            (
                "agent_run_invocation_id",
                "agent_provider_id",
                "agent_provider_plugin_id",
            ),
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run job metadata v2 requires a local operator initiator."
            )
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_JOB_METADATA_FIELDS,
            "agent run job metadata",
            schema_id=AGENT_RUN_JOB_METADATA_SCHEMA_ID,
            schema_version=AGENT_RUN_JOB_METADATA_SCHEMA_VERSION,
        )
        _validate_required_text_fields(
            contract_payload,
            (
                "agent_run_invocation_id",
                "caller_plugin_id",
                "agent_provider_id",
                "agent_provider_plugin_id",
            ),
        )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_job_metadata_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_job_metadata_payload(payload)


def agent_run_move_metadata_payload(
    *,
    agent_run_invocation_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    model_authority_scope_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_move_metadata_payload(
        {
            "schema_id": AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
            "binding_digest": binding_digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": model_authority_scope_digest,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_move_metadata_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _closed_durable_payload(
        payload,
        AGENT_RUN_MOVE_METADATA_FIELDS,
        "agent run move metadata",
        schema_id=AGENT_RUN_MOVE_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MOVE_METADATA_SCHEMA_VERSION,
    )
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_move_metadata_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_move_metadata_payload(payload)


def agent_run_model_inference_intent_payload(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_model_inference_intent_payload(
        {
            "schema_id": AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "schema_version": AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "child_model_invocation_id": child_model_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
            "binding_digest": binding_digest,
            "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": model_authority_scope_digest,
            "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_model_inference_intent_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    common = {
        "agent_run_invocation_id": agent_run_invocation_id,
        "child_model_invocation_id": child_model_invocation_id,
        "job_id": job_id,
        "run_id": run_id,
        "move_id": move_id,
        "agent_provider_id": agent_provider_id,
        "agent_provider_plugin_id": agent_provider_plugin_id,
        "model_provider_id": model_provider_id,
        "model_provider_plugin_id": model_provider_plugin_id,
        "selected_model_id": selected_model_id,
        "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
        "binding_digest": binding_digest,
        "agent_authority_scope_schema_id": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
        "agent_authority_scope_digest": agent_authority_scope_digest,
        "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "model_authority_scope_digest": model_authority_scope_digest,
        "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "payload_persisted": payload_persisted,
        "response_data_persisted": response_data_persisted,
    }
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        host_owned_fields = {
            "execution_profile",
            "agent_authority_scope_schema_id",
            "model_authority_scope_schema_id",
            "request_schema_id",
            "response_schema_id",
        }
        return agent_run_model_inference_intent_payload(
            caller_plugin_id=initiator.caller_plugin_id,
            **{
                key: value
                for key, value in common.items()
                if key not in host_owned_fields
            },
        )
    return parse_agent_run_model_inference_intent_payload(
        {
            "schema_id": AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID,
            "schema_version": AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION,
            "initiator": initiator.payload,
            **common,
        }
    )


def parse_agent_run_model_inference_intent_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run model inference intent")
    if candidate.get("schema_id") == AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_MODEL_INFERENCE_INTENT_V2_FIELDS,
            "agent run model inference intent",
            schema_id=AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_ID,
            schema_version=AGENT_RUN_MODEL_INFERENCE_INTENT_V2_SCHEMA_VERSION,
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run model inference intent v2 requires a local operator initiator."
            )
        caller_fields: tuple[str, ...] = ()
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_MODEL_INFERENCE_INTENT_FIELDS,
            "agent run model inference intent",
            schema_id=AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            schema_version=AGENT_RUN_MODEL_INFERENCE_INTENT_SCHEMA_VERSION,
        )
        caller_fields = ("caller_plugin_id",)
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            *caller_fields,
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    _require_fixed_text(
        "request_schema_id",
        contract_payload["request_schema_id"],
        MODEL_INFER_REQUEST_SCHEMA_ID,
    )
    _require_fixed_text(
        "response_schema_id",
        contract_payload["response_schema_id"],
        MODEL_INFER_RESPONSE_SCHEMA_ID,
    )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_model_inference_intent_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_model_inference_intent_payload(payload)


def agent_run_failure_closure_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    caller_plugin_id: str,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    failure_reason_code: str,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    return parse_agent_run_failure_closure_payload(
        {
            "schema_id": AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
            "schema_version": AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "caller_plugin_id": caller_plugin_id,
            "agent_provider_id": agent_provider_id,
            "agent_provider_plugin_id": agent_provider_plugin_id,
            "model_provider_id": model_provider_id,
            "model_provider_plugin_id": model_provider_plugin_id,
            "selected_model_id": selected_model_id,
            "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
            "binding_digest": binding_digest,
            "agent_authority_scope_digest": agent_authority_scope_digest,
            "model_authority_scope_digest": model_authority_scope_digest,
            "failure_reason_code": failure_reason_code,
            "model_intent_recorded": model_intent_recorded,
            "model_relation_recorded": model_relation_recorded,
            "outer_trace_recorded": outer_trace_recorded,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def agent_run_failure_closure_payload_for_initiator(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_provider_id: str,
    model_provider_plugin_id: str,
    selected_model_id: str,
    binding_digest: str,
    agent_authority_scope_digest: str,
    model_authority_scope_digest: str,
    failure_reason_code: str,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if not isinstance(initiator, AgentRunInitiator):
        raise AgentRunContractValidationError("initiator must be an AgentRunInitiator.")
    common = {
        "agent_run_invocation_id": agent_run_invocation_id,
        "job_id": job_id,
        "run_id": run_id,
        "move_id": move_id,
        "agent_provider_id": agent_provider_id,
        "agent_provider_plugin_id": agent_provider_plugin_id,
        "model_provider_id": model_provider_id,
        "model_provider_plugin_id": model_provider_plugin_id,
        "selected_model_id": selected_model_id,
        "execution_profile": AGENT_RUN_EXECUTION_PROFILE,
        "binding_digest": binding_digest,
        "agent_authority_scope_digest": agent_authority_scope_digest,
        "model_authority_scope_digest": model_authority_scope_digest,
        "failure_reason_code": failure_reason_code,
        "model_intent_recorded": model_intent_recorded,
        "model_relation_recorded": model_relation_recorded,
        "outer_trace_recorded": outer_trace_recorded,
        "payload_persisted": payload_persisted,
        "response_data_persisted": response_data_persisted,
    }
    if initiator.kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        assert initiator.caller_plugin_id is not None
        return agent_run_failure_closure_payload(
            caller_plugin_id=initiator.caller_plugin_id,
            **{key: value for key, value in common.items() if key != "execution_profile"},
        )
    return parse_agent_run_failure_closure_payload(
        {
            "schema_id": AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID,
            "schema_version": AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION,
            "initiator": initiator.payload,
            **common,
        }
    )


def parse_agent_run_failure_closure_payload(payload: Any) -> Mapping[str, Any]:
    candidate = _json_object(payload, "agent run failure closure")
    if candidate.get("schema_id") == AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_FAILURE_CLOSURE_V2_FIELDS,
            "agent run failure closure",
            schema_id=AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_ID,
            schema_version=AGENT_RUN_FAILURE_CLOSURE_V2_SCHEMA_VERSION,
        )
        initiator = AgentRunInitiator.from_payload(contract_payload["initiator"])
        if initiator.kind != AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
            raise AgentRunContractValidationError(
                "agent run failure closure v2 requires a local operator initiator."
            )
        caller_fields: tuple[str, ...] = ()
    else:
        contract_payload = _closed_durable_payload(
            candidate,
            AGENT_RUN_FAILURE_CLOSURE_FIELDS,
            "agent run failure closure",
            schema_id=AGENT_RUN_FAILURE_CLOSURE_SCHEMA_ID,
            schema_version=AGENT_RUN_FAILURE_CLOSURE_SCHEMA_VERSION,
        )
        caller_fields = ("caller_plugin_id",)
    _validate_required_text_fields(
        contract_payload,
        (
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            *caller_fields,
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "selected_model_id",
        ),
    )
    _validate_common_profile_and_digest_fields(contract_payload)
    _required_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    validate_agent_run_failure_reason_code(contract_payload["failure_reason_code"])
    for field_name in (
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
    ):
        _required_bool(field_name, contract_payload[field_name])
    if contract_payload["model_relation_recorded"] and not (
        contract_payload["model_intent_recorded"] and contract_payload["outer_trace_recorded"]
    ):
        raise AgentRunContractValidationError(
            "model_relation_recorded requires model intent and outer trace records."
        )
    return _freeze_durable_payload(contract_payload)


def validate_agent_run_failure_closure_payload(payload: Any) -> Mapping[str, Any]:
    return parse_agent_run_failure_closure_payload(payload)


def validate_agent_run_narrowed_model_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run narrowed model request")
    _require_allowed_fields(
        contract_payload,
        _NARROWED_MODEL_REQUEST_FIELDS,
        "agent run narrowed model request",
    )
    try:
        return ModelInferenceRequest.from_payload(contract_payload).payload
    except ModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError(
            "agent run narrowed model request is invalid."
        ) from exc


def build_agent_run_bound_model_inference_request(
    payload: Any,
    *,
    selected_model_id: str,
) -> ModelInferenceRequest:
    narrowed_payload = validate_agent_run_narrowed_model_request_payload(payload)
    compatible_payload = to_json_compatible(narrowed_payload)
    if not isinstance(compatible_payload, dict):
        raise AgentRunContractValidationError(
            "agent run narrowed model request must be a JSON object."
        )
    compatible_payload["model"] = {"requested_model_id": selected_model_id}
    try:
        return ModelInferenceRequest.from_payload(compatible_payload)
    except ModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError("bound model request is invalid.") from exc


def agent_run_model_inference_relation_participants(
    *,
    move_id: str,
    model_inference_intent_event_id: str,
    model_invocation_started_event_id: str,
    model_invocation_terminal_event_id: str,
    model_inference_trace_event_id: str,
) -> tuple[RelationParticipant, ...]:
    target_ids = (
        move_id,
        model_inference_intent_event_id,
        model_invocation_started_event_id,
        model_invocation_terminal_event_id,
        model_inference_trace_event_id,
    )
    participants = tuple(
        RelationParticipant(
            role=role,
            target_type=target_type,
            target_id=target_id,
            position=position,
        )
        for position, ((role, target_type), target_id) in enumerate(
            zip(_RELATION_PARTICIPANT_CONTRACT, target_ids, strict=True),
            start=1,
        )
    )
    return validate_agent_run_model_inference_relation_participants(participants)


def validate_agent_run_model_inference_relation_participants(
    participants: Sequence[RelationParticipant],
) -> tuple[RelationParticipant, ...]:
    if isinstance(participants, str | bytes | bytearray) or not isinstance(participants, Sequence):
        raise AgentRunContractValidationError("relation participants must be a sequence.")
    normalized = tuple(participants)
    if len(normalized) != len(_RELATION_PARTICIPANT_CONTRACT):
        raise AgentRunContractValidationError(
            "agent run model relation requires five participants."
        )
    try:
        validate_relation_participants(normalized)
    except BraneValidationError as exc:
        raise AgentRunContractValidationError("agent run model relation is invalid.") from exc
    for position, (participant, (expected_role, expected_target_type)) in enumerate(
        zip(normalized, _RELATION_PARTICIPANT_CONTRACT, strict=True),
        start=1,
    ):
        if (
            participant.position != position
            or participant.role != expected_role
            or participant.target_type is not expected_target_type
        ):
            raise AgentRunContractValidationError(
                "agent run model relation participant contract is invalid."
            )
    return normalized


def agent_run_model_inference_relation(
    *,
    relation_id: str,
    source_event_id: str,
    created_at: str,
    move_id: str,
    model_inference_intent_event_id: str,
    model_invocation_started_event_id: str,
    model_invocation_terminal_event_id: str,
    model_inference_trace_event_id: str,
) -> Relation:
    try:
        relation = Relation(
            id=relation_id,
            relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
            participants=agent_run_model_inference_relation_participants(
                move_id=move_id,
                model_inference_intent_event_id=model_inference_intent_event_id,
                model_invocation_started_event_id=model_invocation_started_event_id,
                model_invocation_terminal_event_id=model_invocation_terminal_event_id,
                model_inference_trace_event_id=model_inference_trace_event_id,
            ),
            source_event_id=source_event_id,
            created_at=created_at,
            schema_version=AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
        )
    except BraneValidationError as exc:
        raise AgentRunContractValidationError("agent run model relation is invalid.") from exc
    return validate_agent_run_model_inference_relation(relation)


def validate_agent_run_model_inference_relation(relation: Relation) -> Relation:
    if not isinstance(relation, Relation):
        raise AgentRunContractValidationError("relation must be a Relation.")
    if relation.relation_type != AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE:
        raise AgentRunContractValidationError("agent run model relation type is invalid.")
    if relation.schema_version != AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION:
        raise AgentRunContractValidationError("agent run model relation schema is invalid.")
    validate_agent_run_model_inference_relation_participants(relation.participants)
    return relation


def validate_agent_run_failure_reason_code(value: Any) -> str:
    if not isinstance(value, str) or value not in AGENT_RUN_FAILURE_REASON_CODES:
        raise AgentRunContractValidationError("failure_reason_code is unsupported.")
    return value


@dataclass(frozen=True, slots=True)
class AgentRunHandlerOutcome:
    state: str
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if self.state not in {"succeeded", "failed", AGENT_RUN_OUTCOME_UNKNOWN}:
            raise AgentRunContractValidationError("handler outcome state is unsupported.")
        if self.state == "failed":
            validate_agent_run_failure_reason_code(self.failure_reason)
        elif self.failure_reason is not None:
            raise AgentRunContractValidationError(
                "non-failed handler outcomes cannot have a failure reason."
            )


@dataclass(frozen=True, slots=True)
class AgentRunFailureTerminalShape:
    include_relation: bool
    include_trace: bool

    def __post_init__(self) -> None:
        if type(self.include_relation) is not bool or type(self.include_trace) is not bool:
            raise AgentRunContractValidationError("failure shape flags must be booleans.")
        if self.include_relation and not self.include_trace:
            raise AgentRunContractValidationError(
                "a failure relation requires the outer failure trace."
            )


class AgentRunTerminalWriteStage(StrEnum):
    PROVENANCE = "provenance"
    RELATION = "relation"
    TRACE = "trace"
    CLOSURE = "closure"
    TERMINALIZATION = "terminalization"


def classify_agent_run_handler_outcome(
    *,
    cardinality_violated: bool,
    attempt_state: Any,
    provider_failed: bool,
    provider_result_valid: bool,
) -> AgentRunHandlerOutcome:
    for field_name, value in (
        ("cardinality_violated", cardinality_violated),
        ("provider_failed", provider_failed),
        ("provider_result_valid", provider_result_valid),
    ):
        if type(value) is not bool:
            raise AgentRunContractValidationError(f"{field_name} must be a boolean.")

    if attempt_state is not None and (
        not isinstance(attempt_state, str)
        or attempt_state not in AGENT_RUN_BOUND_MODEL_ATTEMPT_STATES
    ):
        raise AgentRunContractValidationError(AGENT_RUN_HANDLER_OUTCOME_INVALID_REASON)
    if attempt_state == AGENT_RUN_OUTCOME_UNKNOWN:
        return AgentRunHandlerOutcome(state=AGENT_RUN_OUTCOME_UNKNOWN)
    if cardinality_violated:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="bound_model_cardinality_violated",
        )
    if attempt_state is None:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason=(
                "agent_provider_failed" if provider_failed else "bound_model_not_attempted"
            ),
        )
    attempt_failures = {
        "authority_denied": "bound_model_authority_denied",
        "request_invalid": "bound_model_request_invalid",
        "unavailable": "bound_model_unavailable",
        "provenance_invalid": "bound_model_provenance_invalid",
        "response_invalid": "bound_model_response_invalid",
        "failed": "bound_model_failed",
    }
    if attempt_state in attempt_failures:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason=attempt_failures[attempt_state],
        )
    if provider_failed:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="agent_provider_failed",
        )
    if not provider_result_valid:
        return AgentRunHandlerOutcome(
            state="failed",
            failure_reason="agent_provider_result_invalid",
        )
    return AgentRunHandlerOutcome(state="succeeded")


def classify_agent_run_success_terminal_write_failure(
    stage: AgentRunTerminalWriteStage,
) -> str:
    if stage is AgentRunTerminalWriteStage.PROVENANCE:
        return "agent_terminal_provenance_failed"
    if stage is AgentRunTerminalWriteStage.TERMINALIZATION:
        return "agent_terminalization_failed"
    raise AgentRunContractValidationError("success terminal failure stage is unsupported.")


def agent_run_failure_terminal_stage_allows_degraded_retry(
    stage: AgentRunTerminalWriteStage,
) -> bool:
    if not isinstance(stage, AgentRunTerminalWriteStage):
        raise AgentRunContractValidationError("terminal write stage is unsupported.")
    return stage in {
        AgentRunTerminalWriteStage.RELATION,
        AgentRunTerminalWriteStage.TRACE,
    }


def agent_run_failure_terminal_shapes(
    *,
    relation_eligible: bool,
) -> tuple[AgentRunFailureTerminalShape, ...]:
    if type(relation_eligible) is not bool:
        raise AgentRunContractValidationError("relation_eligible must be a boolean.")
    relation_shape = (
        (AgentRunFailureTerminalShape(include_relation=True, include_trace=True),)
        if relation_eligible
        else ()
    )
    return (
        *relation_shape,
        AgentRunFailureTerminalShape(include_relation=False, include_trace=True),
        AgentRunFailureTerminalShape(include_relation=False, include_trace=False),
    )


def select_agent_run_failure_reason(
    active_predicates: Mapping[str, bool] | Iterable[str],
) -> str:
    if isinstance(active_predicates, Mapping):
        unknown = set(active_predicates) - AGENT_RUN_FAILURE_REASON_CODES
        if unknown:
            raise AgentRunContractValidationError("failure predicates contain unknown codes.")
        for value in active_predicates.values():
            if type(value) is not bool:
                raise AgentRunContractValidationError("failure predicate values must be booleans.")
        active_codes = {code for code, active in active_predicates.items() if active}
    else:
        if isinstance(active_predicates, str | bytes | bytearray):
            raise AgentRunContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            )
        try:
            active_codes = set(active_predicates)
        except TypeError as exc:
            raise AgentRunContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            ) from exc
        if not all(isinstance(code, str) for code in active_codes):
            raise AgentRunContractValidationError("failure predicate codes must be strings.")
        if active_codes - AGENT_RUN_FAILURE_REASON_CODES:
            raise AgentRunContractValidationError("failure predicates contain unknown codes.")
    for reason in AGENT_RUN_FAILURE_REASON_PRECEDENCE:
        if reason in active_codes:
            return reason
    raise AgentRunContractValidationError("at least one failure predicate must be active.")


def _validate_agent_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "agent run binding agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_BINDING_FIELDS,
        "agent run binding agent_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_AGENT_PROVIDER_ROLE)
    _required_text("provider_id", provider["provider_id"])
    _required_text("provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "capability_name",
        provider["capability_name"],
        AGENT_RUN_CAPABILITY_NAME,
    )
    _require_fixed_text("risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _required_digest("activated_manifest_digest", provider["activated_manifest_digest"])
    return provider


def _validate_model_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "agent run binding model_provider")
    _require_exact_fields(
        provider,
        _MODEL_PROVIDER_BINDING_FIELDS,
        "agent run binding model_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_MODEL_PROVIDER_ROLE)
    _required_text("provider_id", provider["provider_id"])
    _required_text("provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "capability_name",
        provider["capability_name"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    _require_fixed_text("risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _required_digest("activated_manifest_digest", provider["activated_manifest_digest"])
    _required_text("provider_class", provider["provider_class"])
    _required_text("data_egress_class", provider["data_egress_class"])
    connection_type_id = provider["connection_type_id"]
    if connection_type_id is not None:
        _required_text("connection_type_id", connection_type_id)
    return provider


def _validate_authority_matches_binding(
    *,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_authority_scope: ModelInferenceAuthorityScope,
    binding: AgentRunBinding,
) -> None:
    agent_binding = binding.payload["agent_provider"]
    model_binding = binding.payload["model_provider"]
    model_scope = model_authority_scope.payload
    if (
        agent_provider_id != agent_binding["provider_id"]
        or agent_provider_plugin_id != agent_binding["provider_plugin_id"]
    ):
        raise AgentRunContractValidationError("agent authority does not match binding.")
    if (
        model_scope["provider"]["provider_id"] != model_binding["provider_id"]
        or model_scope["provider"]["provider_plugin_id"] != model_binding["provider_plugin_id"]
        or model_scope["provider"]["provider_class"] != model_binding["provider_class"]
        or model_scope["model"]["model_id"] != binding.payload["selected_model_id"]
        or model_scope["data_egress"]["class"] != model_binding["data_egress_class"]
        or model_scope["connection"]["connection_type_id"] != model_binding["connection_type_id"]
        or model_authority_scope.digest != binding.payload["model_authority_scope_digest"]
    ):
        raise AgentRunContractValidationError("model authority does not match binding.")


def _closed_durable_payload(
    payload: Any,
    expected_fields: frozenset[str],
    field_name: str,
    *,
    schema_id: str,
    schema_version: int,
) -> dict[str, Any]:
    contract_payload = _json_object(payload, field_name)
    _require_exact_fields(contract_payload, expected_fields, field_name)
    _require_fixed_text("schema_id", contract_payload["schema_id"], schema_id)
    _require_schema_version(contract_payload["schema_version"], schema_version, field_name)
    _required_false("payload_persisted", contract_payload["payload_persisted"])
    _required_false(
        "response_data_persisted",
        contract_payload["response_data_persisted"],
    )
    return contract_payload


def _validate_common_profile_and_digest_fields(payload: Mapping[str, Any]) -> None:
    _require_fixed_text(
        "execution_profile",
        payload["execution_profile"],
        AGENT_RUN_EXECUTION_PROFILE,
    )
    _required_digest("binding_digest", payload["binding_digest"])


def _validate_required_text_fields(payload: Mapping[str, Any], fields: Iterable[str]) -> None:
    for field_name in fields:
        _required_text(field_name, payload[field_name])


def _freeze_durable_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise AgentRunContractValidationError("durable agent run payload is invalid.") from exc
    return freeze_json_like(payload)


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise AgentRunContractValidationError("canonical digest payload is invalid.") from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentRunContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise AgentRunContractValidationError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise AgentRunContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_allowed_fields(
    value: Mapping[str, Any],
    allowed_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) - allowed_fields:
        raise AgentRunContractValidationError(f"{field_name} has unsupported fields.")


def _require_required_fields(
    value: Mapping[str, Any],
    required_fields: frozenset[str],
    field_name: str,
) -> None:
    if required_fields - set(value):
        raise AgentRunContractValidationError(f"{field_name} is missing required fields.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise AgentRunContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if type(value) is not int or value != expected:
        raise AgentRunContractValidationError(f"{field_name} schema_version is unsupported.")


def _validate_text_blocks(value: Any, field_name: str) -> None:
    if not isinstance(value, list) or not value:
        raise AgentRunContractValidationError(f"{field_name} must be a non-empty array.")
    for block in value:
        if not isinstance(block, Mapping):
            raise AgentRunContractValidationError(f"{field_name} blocks must be objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} block")
        _require_fixed_text("type", block["type"], "text")
        text = block["text"]
        if not isinstance(text, str) or not text:
            raise AgentRunContractValidationError(
                f"{field_name} block text must be a non-empty string."
            )


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise AgentRunContractValidationError(f"{field_name} must be an empty object.")


def _required_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise AgentRunContractValidationError(f"{field_name} must be a string.")
    if not value or value != value.strip():
        raise AgentRunContractValidationError(f"{field_name} must not be empty or padded.")
    return value


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if _required_text(field_name, value) != expected:
        raise AgentRunContractValidationError(f"{field_name} is unsupported.")


def _required_digest(field_name: str, value: Any) -> str:
    try:
        return validate_scope_digest(value)
    except ScopedPermissionValidationError as exc:
        raise AgentRunContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        ) from exc


def _required_bool(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise AgentRunContractValidationError(f"{field_name} must be a boolean.")
    return value


def _required_false(field_name: str, value: Any) -> None:
    if value is not False:
        raise AgentRunContractValidationError(f"{field_name} must be false.")
