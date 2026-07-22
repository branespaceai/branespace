from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    AGENT_RUN_AGENT_PROVIDER_CLASS,
    AGENT_RUN_AGENT_PROVIDER_ROLE,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_FAILURE_REASON_PRECEDENCE,
    AGENT_RUN_MODEL_PROVIDER_ROLE,
    AGENT_RUN_RISK_CLASS,
    AgentRunContractValidationError,
    AgentRunInitiator,
)
from branespace.kernel.domain.events import EventValidationError, validate_payload
from branespace.kernel.domain.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryOperationAuthorityValidationError,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_MAX_ITEM_COUNT,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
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

AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE = "agent.run.single_move.memory_aware.v1"
AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID = "agent.run.memory_aware.binding.v1"
AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID = (
    "agent.run.memory_aware.runtime_requirement.v1"
)
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID = "agent.run.memory_aware.authority_scope.v1"
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID = "agent.run.memory_aware.job_metadata.v1"
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID = "agent.run.memory_aware.move_metadata.v1"
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID = (
    "agent.run.memory_aware.model_inference_intent.v1"
)
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID = "agent.run.memory_aware.failure_closure.v1"

AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE = "agent.run.memory_recall_provider"
AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE = "agent.run.memory_observe_provider"
AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE = "kernel.agent.move.memory_selection.recorded"

AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION = 1
AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION = 1

AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS = 0
AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS = 64
AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS = 0
AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS = 64
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS = 1
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS = 1
AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS = 1

AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "provider_id",
        "provider_plugin_id",
        "execution_profile",
        "required_model_role",
        "required_model_capability",
        "memory_recall_role",
        "memory_recall_capability",
        "memory_recall_minimum_participants",
        "memory_recall_maximum_participants",
        "memory_observe_role",
        "memory_observe_capability",
        "memory_observe_minimum_participants",
        "memory_observe_maximum_participants",
        "accepted_base_block_registration_attempts",
        "accepted_bound_recall_callback_attempts",
        "accepted_bound_model_callback_attempts",
    )
)
AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "execution_profile",
        "agent_provider",
        "model_provider",
        "selected_model_id",
        "model_authority_scope_digest",
        "memory_recall_providers",
        "memory_observe_providers",
        "runtime_requirement_digest",
    )
)
AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS = frozenset(
    (
        "schema_version",
        "agent_provider",
        "execution_profile",
        "model_authority_scope",
        "memory_recall_authority_scopes",
        "memory_observe_authority_scopes",
        "binding_digest",
    )
)
AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "initiator",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "memory_recall_providers",
        "memory_observe_providers",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS = frozenset(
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
AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "child_model_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "memory_selection_event_id",
        "initiator",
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
AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "initiator",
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
        "memory_selection_recorded",
        "model_intent_recorded",
        "model_relation_recorded",
        "outer_trace_recorded",
        "payload_persisted",
        "response_data_persisted",
    )
)
AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS = frozenset(
    (
        "schema_version",
        "agent_run_invocation_id",
        "job_id",
        "run_id",
        "move_id",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "execution_profile",
        "binding_digest",
        "agent_authority_scope_schema_id",
        "agent_authority_scope_digest",
        "recall_attempted",
        "base_block_count",
        "selected_base_block_count",
        "memory_recall_slots",
        "payload_persisted",
        "response_data_persisted",
    )
)

AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE = (
    "memory_aware_context_invalid",
    "memory_recall_failed",
    "memory_recall_authority_denied",
    "memory_recall_unavailable",
    "memory_selection_unavailable",
    "memory_selection_provenance_invalid",
    *AGENT_RUN_FAILURE_REASON_PRECEDENCE,
)
AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES = frozenset(
    AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE
)

AGENT_RUN_MEMORY_RECALL_SELECTION_SLOT_STATES = frozenset(
    ("contributed", "valid_empty", "optional_failed")
)

_MEMORY_DURABLE_PROVIDER_SLOT_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "participant_ordinal",
        "participant_required",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
)
_MEMORY_SELECTION_SLOT_FIELDS = frozenset(
    (
        "provider_id",
        "provider_plugin_id",
        "participant_ordinal",
        "participant_required",
        "slot_state",
        "recalled_item_count",
        "selected_item_count",
    )
)

_AGENT_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "activated_manifest_digest",
        "runtime_artifact_revision",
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
        "runtime_artifact_revision",
        "provider_class",
        "data_egress_class",
        "connection_type_id",
    )
)
_MEMORY_PROVIDER_BINDING_FIELDS = frozenset(
    (
        "role",
        "binding",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
)
_AGENT_PROVIDER_AUTHORITY_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "provider_class", "direct_egress_class")
)
_MEMORY_PROVIDER_AUTHORITY_FIELDS = frozenset(
    (
        "role",
        "participant_ordinal",
        "participant_required",
        "authority_scope_schema_id",
        "authority_scope",
    )
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_MAX_IDENTIFIER_UTF8_BYTES = 255
_MAX_MODEL_ID_UTF8_BYTES = 255
_MAX_DURABLE_ID_UTF8_BYTES = 255
_MAX_SELECTION_COUNT = 2_147_483_647


class AgentRunMemoryAwareContractValidationError(ValueError):
    """Raised when closed Memory-aware agent-run contract data is invalid."""


@dataclass(frozen=True, slots=True)
class AgentRunMemoryAwareRuntimeRequirementDescriptor:
    """Closed runtime roles and callback bounds for one Memory-aware provider."""

    provider_id: str
    provider_plugin_id: str
    execution_profile: str = AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
    required_model_role: str = AGENT_RUN_MODEL_PROVIDER_ROLE
    required_model_capability: str = MODEL_INFER_CAPABILITY_NAME
    memory_recall_role: str = AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE
    memory_recall_capability: str = MEMORY_RECALL_CAPABILITY_NAME
    memory_recall_minimum_participants: int = AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS
    memory_recall_maximum_participants: int = AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
    memory_observe_role: str = AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
    memory_observe_capability: str = MEMORY_OBSERVE_CAPABILITY_NAME
    memory_observe_minimum_participants: int = AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS
    memory_observe_maximum_participants: int = AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    accepted_base_block_registration_attempts: int = (
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS
    )
    accepted_bound_recall_callback_attempts: int = (
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS
    )
    accepted_bound_model_callback_attempts: int = (
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS
    )
    schema_id: str = AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID
    schema_version: int = AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_VERSION
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        payload = validate_agent_run_memory_aware_runtime_requirement_payload(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "execution_profile": self.execution_profile,
                "required_model_role": self.required_model_role,
                "required_model_capability": self.required_model_capability,
                "memory_recall_role": self.memory_recall_role,
                "memory_recall_capability": self.memory_recall_capability,
                "memory_recall_minimum_participants": (self.memory_recall_minimum_participants),
                "memory_recall_maximum_participants": (self.memory_recall_maximum_participants),
                "memory_observe_role": self.memory_observe_role,
                "memory_observe_capability": self.memory_observe_capability,
                "memory_observe_minimum_participants": (self.memory_observe_minimum_participants),
                "memory_observe_maximum_participants": (self.memory_observe_maximum_participants),
                "accepted_base_block_registration_attempts": (
                    self.accepted_base_block_registration_attempts
                ),
                "accepted_bound_recall_callback_attempts": (
                    self.accepted_bound_recall_callback_attempts
                ),
                "accepted_bound_model_callback_attempts": (
                    self.accepted_bound_model_callback_attempts
                ),
            }
        )
        object.__setattr__(self, "_payload", payload)

    @classmethod
    def from_payload(
        cls,
        payload: Any,
    ) -> AgentRunMemoryAwareRuntimeRequirementDescriptor:
        validated = validate_agent_run_memory_aware_runtime_requirement_payload(payload)
        return cls(
            provider_id=validated["provider_id"],
            provider_plugin_id=validated["provider_plugin_id"],
            execution_profile=validated["execution_profile"],
            required_model_role=validated["required_model_role"],
            required_model_capability=validated["required_model_capability"],
            memory_recall_role=validated["memory_recall_role"],
            memory_recall_capability=validated["memory_recall_capability"],
            memory_recall_minimum_participants=validated["memory_recall_minimum_participants"],
            memory_recall_maximum_participants=validated["memory_recall_maximum_participants"],
            memory_observe_role=validated["memory_observe_role"],
            memory_observe_capability=validated["memory_observe_capability"],
            memory_observe_minimum_participants=validated["memory_observe_minimum_participants"],
            memory_observe_maximum_participants=validated["memory_observe_maximum_participants"],
            accepted_base_block_registration_attempts=validated[
                "accepted_base_block_registration_attempts"
            ],
            accepted_bound_recall_callback_attempts=validated[
                "accepted_bound_recall_callback_attempts"
            ],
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
        return agent_run_memory_aware_runtime_requirement_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryAwareBinding:
    """Content-free exact role binding for one Memory-aware agent operation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_memory_aware_binding_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunMemoryAwareBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        agent_activated_manifest_digest: str,
        agent_runtime_artifact_revision: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_activated_manifest_digest: str,
        model_runtime_artifact_revision: str,
        model_provider_class: str,
        model_data_egress_class: str,
        model_connection_type_id: str | None,
        selected_model_id: str,
        model_authority_scope_digest: str,
        memory_recall_bindings: tuple[MemoryRecallBinding, ...],
        memory_observe_bindings: tuple[MemoryObserveBinding, ...],
        runtime_requirement_digest: str,
    ) -> AgentRunMemoryAwareBinding:
        _require_typed_memory_binding_tuple(
            "memory_recall_bindings",
            memory_recall_bindings,
            MemoryRecallBinding,
        )
        _require_typed_memory_binding_tuple(
            "memory_observe_bindings",
            memory_observe_bindings,
            MemoryObserveBinding,
        )
        return cls(
            {
                "schema_id": AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
                "schema_version": AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION,
                "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                "agent_provider": {
                    "role": AGENT_RUN_AGENT_PROVIDER_ROLE,
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": agent_activated_manifest_digest,
                    "runtime_artifact_revision": agent_runtime_artifact_revision,
                },
                "model_provider": {
                    "role": AGENT_RUN_MODEL_PROVIDER_ROLE,
                    "provider_id": model_provider_id,
                    "provider_plugin_id": model_provider_plugin_id,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": model_activated_manifest_digest,
                    "runtime_artifact_revision": model_runtime_artifact_revision,
                    "provider_class": model_provider_class,
                    "data_egress_class": model_data_egress_class,
                    "connection_type_id": model_connection_type_id,
                },
                "selected_model_id": selected_model_id,
                "model_authority_scope_digest": model_authority_scope_digest,
                "memory_recall_providers": [
                    _memory_binding_entry(binding) for binding in memory_recall_bindings
                ],
                "memory_observe_providers": [
                    _memory_binding_entry(binding) for binding in memory_observe_bindings
                ],
                "runtime_requirement_digest": runtime_requirement_digest,
            }
        )

    @property
    def digest(self) -> str:
        return agent_run_memory_aware_binding_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunMemoryAwareAuthorityScope:
    """Exact outer authority scope derived from a Memory-aware binding."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_memory_aware_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunMemoryAwareAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_authority_scope: ModelInferenceAuthorityScope,
        binding: AgentRunMemoryAwareBinding,
    ) -> AgentRunMemoryAwareAuthorityScope:
        if type(model_authority_scope) is not ModelInferenceAuthorityScope:
            raise AgentRunMemoryAwareContractValidationError(
                "model_authority_scope must be a ModelInferenceAuthorityScope."
            )
        if type(binding) is not AgentRunMemoryAwareBinding:
            raise AgentRunMemoryAwareContractValidationError(
                "binding must be an AgentRunMemoryAwareBinding."
            )
        scope = cls(
            {
                "schema_version": AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "agent_provider": {
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
                    "direct_egress_class": AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
                },
                "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                "model_authority_scope": model_authority_scope.payload,
                "memory_recall_authority_scopes": [
                    _memory_authority_entry(entry, recall=True)
                    for entry in binding.payload["memory_recall_providers"]
                ],
                "memory_observe_authority_scopes": [
                    _memory_authority_entry(entry, recall=False)
                    for entry in binding.payload["memory_observe_providers"]
                ],
                "binding_digest": binding.digest,
            }
        )
        validate_agent_run_memory_aware_authority_scope_matches_binding(scope, binding)
        return scope

    @property
    def schema_id(self) -> str:
        return AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return agent_run_memory_aware_authority_scope_digest(self)


def validate_agent_run_memory_aware_binding_payload(payload: Any) -> Mapping[str, Any]:
    binding = _json_object(payload, "Memory-aware agent run binding")
    _require_exact_fields(
        binding,
        AGENT_RUN_MEMORY_AWARE_BINDING_FIELDS,
        "Memory-aware agent run binding",
    )
    _require_fixed_text(
        "schema_id",
        binding["schema_id"],
        AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    )
    _require_fixed_integer(
        "schema_version",
        binding["schema_version"],
        AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_VERSION,
    )
    _require_fixed_text(
        "execution_profile",
        binding["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    agent_provider = _validate_agent_provider_binding(binding["agent_provider"])
    model_provider = _validate_model_provider_binding(binding["model_provider"])
    selected_model_id = _require_bounded_text(
        "selected_model_id",
        binding["selected_model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )
    model_authority_scope_digest = _require_digest(
        "model_authority_scope_digest",
        binding["model_authority_scope_digest"],
    )
    _require_digest(
        "runtime_requirement_digest",
        binding["runtime_requirement_digest"],
    )

    if agent_provider["provider_plugin_id"] == model_provider["provider_plugin_id"]:
        raise AgentRunMemoryAwareContractValidationError(
            "agent and model providers must be owned by different plugins."
        )
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or model_provider["data_egress_class"] == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunMemoryAwareContractValidationError("bound model provider must be terminal.")

    try:
        derived_model_authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider["provider_id"],
            provider_plugin_id=model_provider["provider_plugin_id"],
            provider_class=model_provider["provider_class"],
            model_id=selected_model_id,
            data_egress_class=model_provider["data_egress_class"],
            connection_type_id=model_provider["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if derived_model_authority_scope.digest != model_authority_scope_digest:
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope_digest does not match binding model metadata."
        )

    memory_recall_providers = _validate_memory_binding_entries(
        binding["memory_recall_providers"],
        recall=True,
        agent_provider=agent_provider,
    )
    memory_observe_providers = _validate_memory_binding_entries(
        binding["memory_observe_providers"],
        recall=False,
        agent_provider=agent_provider,
    )
    _validate_global_provider_and_activation_consistency(
        agent_provider,
        model_provider,
        *memory_recall_providers,
        *memory_observe_providers,
    )
    return freeze_json_like(binding)


def agent_run_memory_aware_binding_digest(
    binding: AgentRunMemoryAwareBinding,
) -> str:
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )
    return _canonical_digest(binding.payload, "Memory-aware agent run binding")


def validate_agent_run_memory_aware_authority_scope_payload(
    payload: Any,
) -> Mapping[str, Any]:
    scope = _json_object(payload, "Memory-aware agent run authority scope")
    _require_exact_fields(
        scope,
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_FIELDS,
        "Memory-aware agent run authority scope",
    )
    _require_fixed_integer(
        "schema_version",
        scope["schema_version"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_VERSION,
    )
    agent_provider = _validate_agent_provider_authority(scope["agent_provider"])
    _require_fixed_text(
        "execution_profile",
        scope["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    try:
        model_authority_scope = ModelInferenceAuthorityScope.from_payload(
            scope["model_authority_scope"]
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope must be a valid model inference authority scope."
        ) from exc
    model_provider = model_authority_scope.payload["provider"]
    _require_identifier(
        "authority model provider_id",
        model_provider["provider_id"],
    )
    _require_identifier(
        "authority model provider_plugin_id",
        model_provider["provider_plugin_id"],
    )
    _require_bounded_text(
        "authority selected model_id",
        model_authority_scope.payload["model"]["model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )
    connection_type_id = model_authority_scope.payload["connection"]["connection_type_id"]
    if connection_type_id is not None:
        _require_identifier(
            "authority model connection_type_id",
            connection_type_id,
        )
    data_egress_class = model_authority_scope.payload["data_egress"]["class"]
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "model_authority_scope must select a terminal provider."
        )

    memory_recall_providers = _validate_memory_authority_entries(
        scope["memory_recall_authority_scopes"],
        recall=True,
    )
    memory_observe_providers = _validate_memory_authority_entries(
        scope["memory_observe_authority_scopes"],
        recall=False,
    )
    _validate_global_provider_identity_consistency(
        agent_provider,
        model_provider,
        *memory_recall_providers,
        *memory_observe_providers,
    )
    _require_digest("binding_digest", scope["binding_digest"])
    return freeze_json_like(scope)


def agent_run_memory_aware_authority_scope_digest(
    scope: AgentRunMemoryAwareAuthorityScope,
) -> str:
    if type(scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    return _canonical_digest(
        scope.payload,
        "Memory-aware agent run authority scope",
    )


def validate_agent_run_memory_aware_authority_scope_matches_binding(
    scope: AgentRunMemoryAwareAuthorityScope,
    binding: AgentRunMemoryAwareBinding,
) -> None:
    """Reject any valid-looking scope that is not the exact binding-derived scope."""

    if type(scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )

    agent_scope = scope.payload["agent_provider"]
    agent_binding = binding.payload["agent_provider"]
    if (
        agent_scope["provider_id"] != agent_binding["provider_id"]
        or agent_scope["provider_plugin_id"] != agent_binding["provider_plugin_id"]
        or scope.payload["binding_digest"] != binding.digest
    ):
        raise AgentRunMemoryAwareContractValidationError("agent authority does not match binding.")

    model_binding = binding.payload["model_provider"]
    try:
        expected_model_authority_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_binding["provider_id"],
            provider_plugin_id=model_binding["provider_plugin_id"],
            provider_class=model_binding["provider_class"],
            model_id=binding.payload["selected_model_id"],
            data_egress_class=model_binding["data_egress_class"],
            connection_type_id=model_binding["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:  # pragma: no cover - binding guards it
        raise AgentRunMemoryAwareContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if (
        scope.payload["model_authority_scope"] != expected_model_authority_scope.payload
        or expected_model_authority_scope.digest != binding.payload["model_authority_scope_digest"]
    ):
        raise AgentRunMemoryAwareContractValidationError("model authority does not match binding.")

    for binding_field, authority_field, recall in (
        (
            "memory_recall_providers",
            "memory_recall_authority_scopes",
            True,
        ),
        (
            "memory_observe_providers",
            "memory_observe_authority_scopes",
            False,
        ),
    ):
        expected = tuple(
            _memory_authority_entry(entry, recall=recall)
            for entry in binding.payload[binding_field]
        )
        actual = tuple(scope.payload[authority_field])
        if actual != expected:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority does not match binding."
            )


def agent_run_memory_aware_job_metadata_payload(
    *,
    agent_run_invocation_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build content-free Job metadata from one exact admitted profile binding."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    return parse_agent_run_memory_aware_job_metadata_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "memory_recall_providers": _memory_durable_provider_slots(
                binding,
                recall=True,
            ),
            "memory_observe_providers": _memory_durable_provider_slots(
                binding,
                recall=False,
            ),
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_job_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_JOB_METADATA_FIELDS,
        "Memory-aware agent run job metadata",
        schema_id=AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_JOB_METADATA_SCHEMA_VERSION,
    )
    _require_durable_id(
        "agent_run_invocation_id",
        contract_payload["agent_run_invocation_id"],
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        contract_payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        contract_payload["agent_provider_plugin_id"],
    )
    if agent_provider_id == agent_provider_plugin_id:
        raise AgentRunMemoryAwareContractValidationError(
            "agent_provider_id must be distinct from agent_provider_plugin_id."
        )
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    provider_ids = {agent_provider_id}
    _validate_memory_durable_provider_slots(
        contract_payload["memory_recall_providers"],
        recall=True,
        provider_ids=provider_ids,
    )
    _validate_memory_durable_provider_slots(
        contract_payload["memory_observe_providers"],
        recall=False,
        provider_ids=provider_ids,
    )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_job_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_job_metadata_payload(payload)


def agent_run_memory_aware_move_metadata_payload(
    *,
    agent_run_invocation_id: str,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build content-free Move metadata for the one terminal model attempt."""

    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_move_metadata_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_move_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_FIELDS,
        "Memory-aware agent run move metadata",
        schema_id=AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_MOVE_METADATA_SCHEMA_VERSION,
    )
    _validate_durable_ids(contract_payload, ("agent_run_invocation_id",))
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "model_authority_scope_schema_id",
        contract_payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_move_metadata_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_move_metadata_payload(payload)


def agent_run_memory_selection_recorded_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_attempted: bool,
    base_block_count: int,
    selected_base_block_count: int,
    memory_recall_slots: tuple[Mapping[str, Any], ...],
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build the metadata-only fact recorded before the terminal model effect."""

    _require_memory_aware_binding_and_scope(binding, authority_scope)
    if type(memory_recall_slots) is not tuple:
        raise AgentRunMemoryAwareContractValidationError(
            "memory_recall_slots must be an exact tuple."
        )
    agent_provider = binding.payload["agent_provider"]
    parsed = parse_agent_run_memory_selection_recorded_payload(
        {
            "schema_version": AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "recall_attempted": recall_attempted,
            "base_block_count": base_block_count,
            "selected_base_block_count": selected_base_block_count,
            "memory_recall_slots": list(memory_recall_slots),
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )
    _validate_memory_selection_matches_binding(parsed, binding, authority_scope)
    return parsed


def parse_agent_run_memory_selection_recorded_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "Memory-aware agent memory selection")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_MEMORY_SELECTION_RECORDED_FIELDS,
        "Memory-aware agent memory selection",
    )
    _require_fixed_integer(
        "schema_version",
        contract_payload["schema_version"],
        AGENT_RUN_MEMORY_SELECTION_PAYLOAD_SCHEMA_VERSION,
    )
    _validate_durable_ids(
        contract_payload,
        ("agent_run_invocation_id", "job_id", "run_id", "move_id"),
    )
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        contract_payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        contract_payload["agent_provider_plugin_id"],
    )
    if agent_provider_id == agent_provider_plugin_id:
        raise AgentRunMemoryAwareContractValidationError(
            "agent_provider_id must be distinct from agent_provider_plugin_id."
        )
    _validate_memory_aware_durable_profile(contract_payload)
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        contract_payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )

    recall_attempted = _require_boolean(
        "recall_attempted",
        contract_payload["recall_attempted"],
    )
    base_block_count = _require_count(
        "base_block_count",
        contract_payload["base_block_count"],
        minimum=1,
        maximum=_MAX_SELECTION_COUNT,
    )
    recall_slots, _summed_recalled_items, summed_selected_items = _validate_memory_selection_slots(
        contract_payload["memory_recall_slots"],
        agent_provider_id=agent_provider_id,
    )
    selected_base_block_count = _require_count(
        "selected_base_block_count",
        contract_payload["selected_base_block_count"],
        minimum=0,
        maximum=_MAX_SELECTION_COUNT,
    )
    if selected_base_block_count > base_block_count:
        raise AgentRunMemoryAwareContractValidationError(
            "selected_base_block_count exceeds base_block_count."
        )
    if selected_base_block_count + summed_selected_items < 1:
        raise AgentRunMemoryAwareContractValidationError(
            "Memory-aware model selection must select at least one reference."
        )
    if not recall_attempted and recall_slots:
        raise AgentRunMemoryAwareContractValidationError(
            "unattempted Recall must not record slots."
        )
    _require_durable_false_flags(contract_payload)
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_selection_recorded_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_selection_recorded_payload(payload)


def agent_run_memory_aware_model_inference_intent_payload(
    *,
    agent_run_invocation_id: str,
    child_model_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    memory_selection_event_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build the exact pre-effect model intent linked to Memory selection."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_model_inference_intent_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
            "schema_version": (AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION),
            "agent_run_invocation_id": agent_run_invocation_id,
            "child_model_invocation_id": child_model_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "memory_selection_event_id": memory_selection_event_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_schema_id": (AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID),
            "agent_authority_scope_digest": authority_scope.digest,
            "model_authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_model_inference_intent_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_FIELDS,
        "Memory-aware agent run model inference intent",
        schema_id=AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
        schema_version=(AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_VERSION),
    )
    _validate_durable_ids(
        contract_payload,
        (
            "agent_run_invocation_id",
            "child_model_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "memory_selection_event_id",
        ),
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _validate_memory_aware_authority_identity(contract_payload)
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
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_model_inference_intent_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_model_inference_intent_payload(payload)


def agent_run_memory_aware_failure_closure_payload(
    *,
    agent_run_invocation_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    initiator: AgentRunInitiator,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    failure_reason_code: str,
    memory_selection_recorded: bool,
    model_intent_recorded: bool,
    model_relation_recorded: bool,
    outer_trace_recorded: bool,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    """Build a closed failure fact without semantic or provider result content."""

    _require_agent_run_initiator(initiator)
    _require_memory_aware_binding_and_scope(binding, authority_scope)
    agent_provider = binding.payload["agent_provider"]
    model_provider = binding.payload["model_provider"]
    return parse_agent_run_memory_aware_failure_closure_payload(
        {
            "schema_id": AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
            "schema_version": AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION,
            "agent_run_invocation_id": agent_run_invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "initiator": initiator.payload,
            "agent_provider_id": agent_provider["provider_id"],
            "agent_provider_plugin_id": agent_provider["provider_plugin_id"],
            "model_provider_id": model_provider["provider_id"],
            "model_provider_plugin_id": model_provider["provider_plugin_id"],
            "selected_model_id": binding.payload["selected_model_id"],
            "execution_profile": AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            "binding_digest": binding.digest,
            "agent_authority_scope_digest": authority_scope.digest,
            "model_authority_scope_digest": binding.payload["model_authority_scope_digest"],
            "failure_reason_code": failure_reason_code,
            "memory_selection_recorded": memory_selection_recorded,
            "model_intent_recorded": model_intent_recorded,
            "model_relation_recorded": model_relation_recorded,
            "outer_trace_recorded": outer_trace_recorded,
            "payload_persisted": payload_persisted,
            "response_data_persisted": response_data_persisted,
        }
    )


def parse_agent_run_memory_aware_failure_closure_payload(
    payload: Any,
) -> Mapping[str, Any]:
    contract_payload = _closed_memory_aware_durable_payload(
        payload,
        AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_FIELDS,
        "Memory-aware agent run failure closure",
        schema_id=AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_ID,
        schema_version=AGENT_RUN_MEMORY_AWARE_FAILURE_CLOSURE_SCHEMA_VERSION,
    )
    _validate_durable_ids(
        contract_payload,
        ("agent_run_invocation_id", "job_id", "run_id", "move_id"),
    )
    _validate_agent_run_initiator_payload(contract_payload["initiator"])
    _validate_agent_and_model_durable_identity(contract_payload)
    _validate_memory_aware_durable_profile(contract_payload)
    _require_digest(
        "agent_authority_scope_digest",
        contract_payload["agent_authority_scope_digest"],
    )
    _require_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    validate_agent_run_memory_aware_failure_reason_code(contract_payload["failure_reason_code"])
    memory_selection_recorded = _require_boolean(
        "memory_selection_recorded",
        contract_payload["memory_selection_recorded"],
    )
    model_intent_recorded = _require_boolean(
        "model_intent_recorded",
        contract_payload["model_intent_recorded"],
    )
    model_relation_recorded = _require_boolean(
        "model_relation_recorded",
        contract_payload["model_relation_recorded"],
    )
    outer_trace_recorded = _require_boolean(
        "outer_trace_recorded",
        contract_payload["outer_trace_recorded"],
    )
    if model_intent_recorded and not memory_selection_recorded:
        raise AgentRunMemoryAwareContractValidationError(
            "model_intent_recorded requires a Memory selection record."
        )
    if model_relation_recorded and not (
        memory_selection_recorded and model_intent_recorded and outer_trace_recorded
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "model_relation_recorded requires selection, intent, and outer trace records."
        )
    failure_reason = contract_payload["failure_reason_code"]
    if failure_reason in {
        "memory_recall_failed",
        "memory_recall_authority_denied",
        "memory_recall_unavailable",
        "memory_selection_unavailable",
    } and (memory_selection_recorded or model_intent_recorded or model_relation_recorded):
        raise AgentRunMemoryAwareContractValidationError(
            "pre-selection Memory failure must not record selection or model lineage."
        )
    if failure_reason == "memory_selection_provenance_invalid" and (
        model_intent_recorded or model_relation_recorded
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "invalid Memory selection provenance must precede model lineage."
        )
    return _freeze_memory_aware_durable_payload(contract_payload)


def validate_agent_run_memory_aware_failure_closure_payload(
    payload: Any,
) -> Mapping[str, Any]:
    return parse_agent_run_memory_aware_failure_closure_payload(payload)


def validate_agent_run_memory_aware_failure_reason_code(value: Any) -> str:
    if type(value) is not str or value not in AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES:
        raise AgentRunMemoryAwareContractValidationError("failure_reason_code is unsupported.")
    return value


def select_agent_run_memory_aware_failure_reason(
    active_predicates: Mapping[str, bool] | Iterable[str],
) -> str:
    """Select one exact Memory-aware failure code in durable precedence order."""

    if isinstance(active_predicates, Mapping):
        unknown = set(active_predicates) - AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES
        if unknown:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates contain unknown codes."
            )
        for value in active_predicates.values():
            if type(value) is not bool:
                raise AgentRunMemoryAwareContractValidationError(
                    "failure predicate values must be booleans."
                )
        active_codes = {code for code, active in active_predicates.items() if active}
    else:
        if isinstance(active_predicates, str | bytes | bytearray):
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            )
        try:
            active_codes = set(active_predicates)
        except TypeError as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates must be a mapping or iterable of codes."
            ) from exc
        if not all(isinstance(code, str) for code in active_codes):
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicate codes must be strings."
            )
        if active_codes - AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_CODES:
            raise AgentRunMemoryAwareContractValidationError(
                "failure predicates contain unknown codes."
            )
    for reason in AGENT_RUN_MEMORY_AWARE_FAILURE_REASON_PRECEDENCE:
        if reason in active_codes:
            return reason
    raise AgentRunMemoryAwareContractValidationError(
        "at least one failure predicate must be active."
    )


def validate_agent_run_memory_aware_runtime_requirement_payload(
    payload: Any,
) -> Mapping[str, Any]:
    requirement = _json_object(payload, "Memory-aware agent run runtime requirement")
    _require_exact_fields(
        requirement,
        AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS,
        "Memory-aware agent run runtime requirement",
    )
    _require_fixed_text(
        "schema_id",
        requirement["schema_id"],
        AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID,
    )
    _require_fixed_integer(
        "schema_version",
        requirement["schema_version"],
        AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
    )
    _require_identifier("provider_id", requirement["provider_id"])
    _require_identifier("provider_plugin_id", requirement["provider_plugin_id"])
    _require_fixed_text(
        "execution_profile",
        requirement["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    _require_fixed_text(
        "required_model_role",
        requirement["required_model_role"],
        AGENT_RUN_MODEL_PROVIDER_ROLE,
    )
    _require_fixed_text(
        "required_model_capability",
        requirement["required_model_capability"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    _require_fixed_text(
        "memory_recall_role",
        requirement["memory_recall_role"],
        AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    )
    _require_fixed_text(
        "memory_recall_capability",
        requirement["memory_recall_capability"],
        MEMORY_RECALL_CAPABILITY_NAME,
    )
    _require_fixed_integer(
        "memory_recall_minimum_participants",
        requirement["memory_recall_minimum_participants"],
        AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
    )
    _require_fixed_integer(
        "memory_recall_maximum_participants",
        requirement["memory_recall_maximum_participants"],
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    )
    _require_fixed_text(
        "memory_observe_role",
        requirement["memory_observe_role"],
        AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    )
    _require_fixed_text(
        "memory_observe_capability",
        requirement["memory_observe_capability"],
        MEMORY_OBSERVE_CAPABILITY_NAME,
    )
    _require_fixed_integer(
        "memory_observe_minimum_participants",
        requirement["memory_observe_minimum_participants"],
        AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
    )
    _require_fixed_integer(
        "memory_observe_maximum_participants",
        requirement["memory_observe_maximum_participants"],
        AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    )
    _require_fixed_integer(
        "accepted_base_block_registration_attempts",
        requirement["accepted_base_block_registration_attempts"],
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS,
    )
    _require_fixed_integer(
        "accepted_bound_recall_callback_attempts",
        requirement["accepted_bound_recall_callback_attempts"],
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS,
    )
    _require_fixed_integer(
        "accepted_bound_model_callback_attempts",
        requirement["accepted_bound_model_callback_attempts"],
        AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    )
    return freeze_json_like(requirement)


def agent_run_memory_aware_runtime_requirement_digest(
    requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor,
) -> str:
    if not isinstance(requirement, AgentRunMemoryAwareRuntimeRequirementDescriptor):
        raise AgentRunMemoryAwareContractValidationError(
            "requirement must be an AgentRunMemoryAwareRuntimeRequirementDescriptor."
        )
    try:
        return scoped_authority_scope_digest(requirement.payload)
    except ScopedPermissionValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "Memory-aware agent run runtime requirement digest is invalid."
        ) from exc


def _require_agent_run_initiator(value: Any) -> AgentRunInitiator:
    if not isinstance(value, AgentRunInitiator):
        raise AgentRunMemoryAwareContractValidationError("initiator must be an AgentRunInitiator.")
    return value


def _validate_agent_run_initiator_payload(value: Any) -> AgentRunInitiator:
    try:
        return AgentRunInitiator.from_payload(value)
    except AgentRunContractValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError("initiator is invalid.") from exc


def _require_memory_aware_binding_and_scope(
    binding: Any,
    authority_scope: Any,
) -> None:
    if type(binding) is not AgentRunMemoryAwareBinding:
        raise AgentRunMemoryAwareContractValidationError(
            "binding must be an AgentRunMemoryAwareBinding."
        )
    if type(authority_scope) is not AgentRunMemoryAwareAuthorityScope:
        raise AgentRunMemoryAwareContractValidationError(
            "authority_scope must be an AgentRunMemoryAwareAuthorityScope."
        )
    validate_agent_run_memory_aware_authority_scope_matches_binding(
        authority_scope,
        binding,
    )


def _closed_memory_aware_durable_payload(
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
    _require_fixed_integer(
        "schema_version",
        contract_payload["schema_version"],
        schema_version,
    )
    _require_durable_false_flags(contract_payload)
    return contract_payload


def _validate_memory_aware_durable_profile(payload: Mapping[str, Any]) -> None:
    _require_fixed_text(
        "execution_profile",
        payload["execution_profile"],
        AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    )
    _require_digest("binding_digest", payload["binding_digest"])


def _validate_memory_aware_authority_identity(payload: Mapping[str, Any]) -> None:
    _require_fixed_text(
        "agent_authority_scope_schema_id",
        payload["agent_authority_scope_schema_id"],
        AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "agent_authority_scope_digest",
        payload["agent_authority_scope_digest"],
    )
    _require_fixed_text(
        "model_authority_scope_schema_id",
        payload["model_authority_scope_schema_id"],
        MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    )
    _require_digest(
        "model_authority_scope_digest",
        payload["model_authority_scope_digest"],
    )


def _validate_agent_and_model_durable_identity(payload: Mapping[str, Any]) -> None:
    agent_provider_id = _require_identifier(
        "agent_provider_id",
        payload["agent_provider_id"],
    )
    agent_provider_plugin_id = _require_identifier(
        "agent_provider_plugin_id",
        payload["agent_provider_plugin_id"],
    )
    model_provider_id = _require_identifier(
        "model_provider_id",
        payload["model_provider_id"],
    )
    model_provider_plugin_id = _require_identifier(
        "model_provider_plugin_id",
        payload["model_provider_plugin_id"],
    )
    if (
        agent_provider_id in (agent_provider_plugin_id, model_provider_id)
        or model_provider_id == model_provider_plugin_id
        or agent_provider_plugin_id == model_provider_plugin_id
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "durable provider identities must be distinct."
        )
    _require_bounded_text(
        "selected_model_id",
        payload["selected_model_id"],
        maximum_utf8_bytes=_MAX_MODEL_ID_UTF8_BYTES,
    )


def _validate_durable_ids(
    payload: Mapping[str, Any],
    field_names: tuple[str, ...],
) -> None:
    for field_name in field_names:
        _require_durable_id(field_name, payload[field_name])


def _require_durable_id(field_name: str, value: Any) -> str:
    return _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=_MAX_DURABLE_ID_UTF8_BYTES,
    )


def _freeze_memory_aware_durable_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "Memory-aware durable payload is invalid."
        ) from exc
    return freeze_json_like(payload)


def _require_durable_false_flags(payload: Mapping[str, Any]) -> None:
    for field_name in ("payload_persisted", "response_data_persisted"):
        if payload[field_name] is not False:
            raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be exactly false.")


def _require_boolean(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a boolean.")
    return value


def _require_count(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be an integer between {minimum} and {maximum}."
        )
    return value


def _memory_durable_provider_slots(
    binding: AgentRunMemoryAwareBinding,
    *,
    recall: bool,
) -> list[Mapping[str, Any]]:
    field_name = "memory_recall_providers" if recall else "memory_observe_providers"
    slots: list[Mapping[str, Any]] = []
    for entry in binding.payload[field_name]:
        nested_binding = entry["binding"]
        provider = nested_binding["provider"]
        participant = nested_binding["participant"]
        slots.append(
            {
                "provider_id": provider["provider_id"],
                "provider_plugin_id": provider["provider_plugin_id"],
                "participant_ordinal": participant["ordinal"],
                "participant_required": participant["required"],
                "binding_digest": entry["binding_digest"],
                "authority_scope_schema_id": entry["authority_scope_schema_id"],
                "authority_scope_digest": entry["authority_scope_digest"],
            }
        )
    return slots


def _validate_memory_durable_provider_slots(
    value: Any,
    *,
    recall: bool,
    provider_ids: set[str],
) -> tuple[Mapping[str, Any], ...]:
    field_name = "memory_recall_providers" if recall else "memory_observe_providers"
    entries = _require_json_array(field_name, value)
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if recall
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(entries) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    authority_schema_id = (
        MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        if recall
        else MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
    )
    validated: list[Mapping[str, Any]] = []
    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, f"{field_name} entry")
        _require_exact_fields(
            entry,
            _MEMORY_DURABLE_PROVIDER_SLOT_FIELDS,
            f"{field_name} entry",
        )
        provider_id = _require_identifier(
            "Memory provider_id",
            entry["provider_id"],
        )
        provider_plugin_id = _require_identifier(
            "Memory provider_plugin_id",
            entry["provider_plugin_id"],
        )
        if provider_id == provider_plugin_id or provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory provider identities must be distinct."
            )
        provider_ids.add(provider_id)
        ordinal = _require_count(
            "Memory participant_ordinal",
            entry["participant_ordinal"],
            minimum=0,
            maximum=maximum_participants - 1,
        )
        if ordinal != position:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        _require_boolean(
            "Memory participant_required",
            entry["participant_required"],
        )
        _require_digest("Memory binding_digest", entry["binding_digest"])
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            authority_schema_id,
        )
        _require_digest(
            "Memory authority_scope_digest",
            entry["authority_scope_digest"],
        )
        validated.append(entry)
    return tuple(validated)


def _validate_memory_selection_slots(
    value: Any,
    *,
    agent_provider_id: str,
) -> tuple[tuple[Mapping[str, Any], ...], int, int]:
    entries = _require_json_array("memory_recall_slots", value)
    if len(entries) > AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS:
        raise AgentRunMemoryAwareContractValidationError(
            "memory_recall_slots exceeds the supported participant count."
        )
    provider_ids = {agent_provider_id}
    validated: list[Mapping[str, Any]] = []
    recalled_total = 0
    selected_total = 0
    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, "memory_recall_slots entry")
        _require_exact_fields(
            entry,
            _MEMORY_SELECTION_SLOT_FIELDS,
            "memory_recall_slots entry",
        )
        provider_id = _require_identifier(
            "Memory selection provider_id",
            entry["provider_id"],
        )
        provider_plugin_id = _require_identifier(
            "Memory selection provider_plugin_id",
            entry["provider_plugin_id"],
        )
        if provider_id == provider_plugin_id or provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection provider identities must be distinct."
            )
        provider_ids.add(provider_id)
        ordinal = _require_count(
            "Memory selection participant_ordinal",
            entry["participant_ordinal"],
            minimum=0,
            maximum=AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS - 1,
        )
        if ordinal != position:
            raise AgentRunMemoryAwareContractValidationError(
                "memory_recall_slots participant ordinals must be dense and ordered."
            )
        participant_required = _require_boolean(
            "Memory selection participant_required",
            entry["participant_required"],
        )
        slot_state = entry["slot_state"]
        if (
            type(slot_state) is not str
            or slot_state not in AGENT_RUN_MEMORY_RECALL_SELECTION_SLOT_STATES
        ):
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection slot_state is unsupported."
            )
        recalled_item_count = _require_count(
            "Memory selection recalled_item_count",
            entry["recalled_item_count"],
            minimum=0,
            maximum=MEMORY_RECALL_MAX_ITEM_COUNT,
        )
        selected_item_count = _require_count(
            "Memory selection selected_item_count",
            entry["selected_item_count"],
            minimum=0,
            maximum=MEMORY_RECALL_MAX_ITEM_COUNT,
        )
        if selected_item_count > recalled_item_count:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection selected_item_count exceeds recalled_item_count."
            )
        if slot_state == "contributed":
            if recalled_item_count < 1:
                raise AgentRunMemoryAwareContractValidationError(
                    "a contributed Memory slot must contain recalled items."
                )
        elif recalled_item_count or selected_item_count:
            raise AgentRunMemoryAwareContractValidationError(
                "a non-contributing Memory slot must have zero item counts."
            )
        if slot_state == "optional_failed" and participant_required:
            raise AgentRunMemoryAwareContractValidationError(
                "a required Memory slot must not be optional_failed."
            )
        recalled_total += recalled_item_count
        selected_total += selected_item_count
        validated.append(entry)
    return tuple(validated), recalled_total, selected_total


def _validate_memory_selection_matches_binding(
    payload: Mapping[str, Any],
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
) -> None:
    agent_provider = binding.payload["agent_provider"]
    if (
        payload["agent_provider_id"] != agent_provider["provider_id"]
        or payload["agent_provider_plugin_id"] != agent_provider["provider_plugin_id"]
        or payload["binding_digest"] != binding.digest
        or payload["agent_authority_scope_digest"] != authority_scope.digest
    ):
        raise AgentRunMemoryAwareContractValidationError(
            "Memory selection identity does not match binding and authority."
        )
    if not payload["recall_attempted"]:
        return
    expected_entries = binding.payload["memory_recall_providers"]
    actual_slots = payload["memory_recall_slots"]
    if len(actual_slots) != len(expected_entries):
        raise AgentRunMemoryAwareContractValidationError(
            "Memory selection slots do not match the bound Recall plan."
        )
    for actual, expected_entry in zip(actual_slots, expected_entries, strict=True):
        nested_binding = expected_entry["binding"]
        provider = nested_binding["provider"]
        participant = nested_binding["participant"]
        expected_identity = (
            provider["provider_id"],
            provider["provider_plugin_id"],
            participant["ordinal"],
            participant["required"],
        )
        actual_identity = (
            actual["provider_id"],
            actual["provider_plugin_id"],
            actual["participant_ordinal"],
            actual["participant_required"],
        )
        if actual_identity != expected_identity:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory selection slots do not match the bound Recall plan."
            )


def _require_typed_memory_binding_tuple(
    field_name: str,
    value: Any,
    expected_type: type[MemoryRecallBinding] | type[MemoryObserveBinding],
) -> None:
    if type(value) is not tuple:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be an exact tuple.")
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if expected_type is MemoryRecallBinding
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(value) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    for binding in value:
        if type(binding) is not expected_type:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains an invalid binding type."
            )


def _memory_binding_entry(
    binding: MemoryRecallBinding | MemoryObserveBinding,
) -> Mapping[str, Any]:
    if type(binding) is MemoryRecallBinding:
        role = AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE
        authority_scope = MemoryRecallAuthorityScope.from_binding(binding)
    elif type(binding) is MemoryObserveBinding:
        role = AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
        authority_scope = MemoryObserveAuthorityScope.from_binding(binding)
    else:  # pragma: no cover - the typed tuple gate owns public reachability
        raise AgentRunMemoryAwareContractValidationError("Memory provider binding type is invalid.")
    return {
        "role": role,
        "binding": binding.payload,
        "binding_digest": binding.digest,
        "authority_scope_schema_id": authority_scope.schema_id,
        "authority_scope_digest": authority_scope.digest,
    }


def _validate_agent_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent run agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_BINDING_FIELDS,
        "Memory-aware agent run agent_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_AGENT_PROVIDER_ROLE)
    _require_identifier("agent provider_id", provider["provider_id"])
    _require_identifier("agent provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "agent capability_name",
        provider["capability_name"],
        AGENT_RUN_CAPABILITY_NAME,
    )
    _require_fixed_text("agent risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _require_digest(
        "agent activated_manifest_digest",
        provider["activated_manifest_digest"],
    )
    _require_digest(
        "agent runtime_artifact_revision",
        provider["runtime_artifact_revision"],
    )
    return provider


def _validate_model_provider_binding(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent run model_provider")
    _require_exact_fields(
        provider,
        _MODEL_PROVIDER_BINDING_FIELDS,
        "Memory-aware agent run model_provider",
    )
    _require_fixed_text("role", provider["role"], AGENT_RUN_MODEL_PROVIDER_ROLE)
    _require_identifier("model provider_id", provider["provider_id"])
    _require_identifier("model provider_plugin_id", provider["provider_plugin_id"])
    _require_fixed_text(
        "model capability_name",
        provider["capability_name"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    _require_fixed_text("model risk_class", provider["risk_class"], AGENT_RUN_RISK_CLASS)
    _require_digest(
        "model activated_manifest_digest",
        provider["activated_manifest_digest"],
    )
    _require_digest(
        "model runtime_artifact_revision",
        provider["runtime_artifact_revision"],
    )
    _require_bounded_text(
        "model provider_class",
        provider["provider_class"],
        maximum_utf8_bytes=_MAX_IDENTIFIER_UTF8_BYTES,
    )
    _require_bounded_text(
        "model data_egress_class",
        provider["data_egress_class"],
        maximum_utf8_bytes=_MAX_IDENTIFIER_UTF8_BYTES,
    )
    connection_type_id = provider["connection_type_id"]
    if connection_type_id is not None:
        _require_identifier(
            "model connection_type_id",
            connection_type_id,
        )
    return provider


def _validate_memory_binding_entries(
    value: Any,
    *,
    recall: bool,
    agent_provider: Mapping[str, Any],
) -> tuple[Mapping[str, Any], ...]:
    field_name = "memory_recall_providers" if recall else "memory_observe_providers"
    entries = _require_json_array(field_name, value)
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if recall
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(entries) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    expected_role = (
        AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE if recall else AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
    )
    expected_authority_schema_id = (
        MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        if recall
        else MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
    )
    provider_ids: set[str] = set()
    participant_ordinals: set[int] = set()
    providers: list[Mapping[str, Any]] = []

    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, f"{field_name} entry")
        _require_exact_fields(
            entry,
            _MEMORY_PROVIDER_BINDING_FIELDS,
            f"{field_name} entry",
        )
        _require_fixed_text("Memory provider role", entry["role"], expected_role)
        memory_binding = _parse_memory_binding(entry["binding"], recall=recall)
        participant = memory_binding.payload["participant"]
        ordinal = participant["ordinal"]
        if ordinal != position or ordinal in participant_ordinals:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        participant_ordinals.add(ordinal)

        caller = memory_binding.payload["caller"]
        if (
            caller["plugin_id"] != agent_provider["provider_plugin_id"]
            or caller["activated_manifest_digest"] != agent_provider["activated_manifest_digest"]
        ):
            raise AgentRunMemoryAwareContractValidationError(
                "Memory binding caller does not match the outer agent provider."
            )

        provider = memory_binding.payload["provider"]
        provider_id = provider["provider_id"]
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)

        binding_digest = _require_digest(
            "Memory binding_digest",
            entry["binding_digest"],
        )
        if binding_digest != memory_binding.digest:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory binding_digest does not match the nested binding."
            )
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            expected_authority_schema_id,
        )
        derived_authority_scope = _memory_authority_scope_from_binding(
            memory_binding,
            recall=recall,
        )
        authority_scope_digest = _require_digest(
            "Memory authority_scope_digest",
            entry["authority_scope_digest"],
        )
        if authority_scope_digest != derived_authority_scope.digest:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority_scope_digest does not match the nested binding."
            )
        providers.append(provider)
    return tuple(providers)


def _validate_global_provider_and_activation_consistency(
    *providers: Mapping[str, Any],
) -> None:
    _validate_global_provider_identity_consistency(*providers)
    activation_by_plugin: dict[str, tuple[str, str]] = {}
    for provider in providers:
        provider_plugin_id = provider["provider_plugin_id"]
        activation = (
            provider["activated_manifest_digest"],
            provider["runtime_artifact_revision"],
        )
        existing = activation_by_plugin.setdefault(provider_plugin_id, activation)
        if existing != activation:
            raise AgentRunMemoryAwareContractValidationError(
                "one plugin must not be bound to multiple active runtime artifacts."
            )


def _validate_global_provider_identity_consistency(
    *providers: Mapping[str, Any],
) -> None:
    provider_ids: set[str] = set()
    for provider in providers:
        provider_id = provider["provider_id"]
        provider_plugin_id = provider["provider_plugin_id"]
        if provider_id == provider_plugin_id:
            raise AgentRunMemoryAwareContractValidationError(
                "provider_id must be distinct from provider_plugin_id."
            )
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware contract contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)


def _validate_agent_provider_authority(value: Any) -> Mapping[str, Any]:
    provider = _json_object(value, "Memory-aware agent authority agent_provider")
    _require_exact_fields(
        provider,
        _AGENT_PROVIDER_AUTHORITY_FIELDS,
        "Memory-aware agent authority agent_provider",
    )
    _require_identifier("authority agent provider_id", provider["provider_id"])
    _require_identifier(
        "authority agent provider_plugin_id",
        provider["provider_plugin_id"],
    )
    _require_fixed_text(
        "authority agent provider_class",
        provider["provider_class"],
        AGENT_RUN_AGENT_PROVIDER_CLASS,
    )
    _require_fixed_text(
        "authority agent direct_egress_class",
        provider["direct_egress_class"],
        AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    )
    return provider


def _validate_memory_authority_entries(
    value: Any,
    *,
    recall: bool,
) -> tuple[Mapping[str, Any], ...]:
    field_name = "memory_recall_authority_scopes" if recall else "memory_observe_authority_scopes"
    entries = _require_json_array(field_name, value)
    maximum_participants = (
        AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
        if recall
        else AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    )
    if len(entries) > maximum_participants:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} exceeds the supported participant count."
        )
    expected_role = (
        AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE if recall else AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
    )
    expected_authority_schema_id = (
        MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID
        if recall
        else MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID
    )
    provider_ids: set[str] = set()
    participant_ordinals: set[int] = set()
    providers: list[Mapping[str, Any]] = []

    for position, raw_entry in enumerate(entries):
        entry = _json_object(raw_entry, f"{field_name} entry")
        _require_exact_fields(
            entry,
            _MEMORY_PROVIDER_AUTHORITY_FIELDS,
            f"{field_name} entry",
        )
        _require_fixed_text("Memory authority role", entry["role"], expected_role)
        ordinal = entry["participant_ordinal"]
        if type(ordinal) is not int or ordinal != position or ordinal in participant_ordinals:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} participant ordinals must be dense and ordered."
            )
        participant_ordinals.add(ordinal)
        if type(entry["participant_required"]) is not bool:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory authority participant_required must be a boolean."
            )
        _require_fixed_text(
            "Memory authority_scope_schema_id",
            entry["authority_scope_schema_id"],
            expected_authority_schema_id,
        )
        memory_scope = _parse_memory_authority_scope(
            entry["authority_scope"],
            recall=recall,
        )
        provider_id = memory_scope.payload["provider"]["provider_id"]
        if provider_id in provider_ids:
            raise AgentRunMemoryAwareContractValidationError(
                f"{field_name} contains a duplicate provider_id."
            )
        provider_ids.add(provider_id)
        providers.append(memory_scope.payload["provider"])
    return tuple(providers)


def _memory_authority_entry(
    binding_entry: Mapping[str, Any],
    *,
    recall: bool,
) -> Mapping[str, Any]:
    memory_binding = _parse_memory_binding(binding_entry["binding"], recall=recall)
    authority_scope = _memory_authority_scope_from_binding(
        memory_binding,
        recall=recall,
    )
    participant = memory_binding.payload["participant"]
    return {
        "role": (
            AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE
            if recall
            else AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE
        ),
        "participant_ordinal": participant["ordinal"],
        "participant_required": participant["required"],
        "authority_scope_schema_id": authority_scope.schema_id,
        "authority_scope": authority_scope.payload,
    }


def _parse_memory_binding(
    payload: Any,
    *,
    recall: bool,
) -> MemoryRecallBinding | MemoryObserveBinding:
    try:
        if recall:
            return MemoryRecallBinding.from_payload(payload)
        return MemoryObserveBinding.from_payload(payload)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory binding is invalid."
        ) from exc


def _memory_authority_scope_from_binding(
    binding: MemoryRecallBinding | MemoryObserveBinding,
    *,
    recall: bool,
) -> MemoryRecallAuthorityScope | MemoryObserveAuthorityScope:
    try:
        if recall:
            if type(binding) is not MemoryRecallBinding:
                raise MemoryOperationAuthorityValidationError(
                    "binding must be a MemoryRecallBinding."
                )
            return MemoryRecallAuthorityScope.from_binding(binding)
        if type(binding) is not MemoryObserveBinding:
            raise MemoryOperationAuthorityValidationError("binding must be a MemoryObserveBinding.")
        return MemoryObserveAuthorityScope.from_binding(binding)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory authority scope is invalid."
        ) from exc


def _parse_memory_authority_scope(
    payload: Any,
    *,
    recall: bool,
) -> MemoryRecallAuthorityScope | MemoryObserveAuthorityScope:
    try:
        if recall:
            return MemoryRecallAuthorityScope.from_payload(payload)
        return MemoryObserveAuthorityScope.from_payload(payload)
    except MemoryOperationAuthorityValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            "nested Memory authority scope is invalid."
        ) from exc


def _canonical_digest(payload: Mapping[str, Any], field_name: str) -> str:
    try:
        return scoped_authority_scope_digest(payload)
    except ScopedPermissionValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} digest is invalid."
        ) from exc


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON object.")
    try:
        _require_builtin_json_types(value, active_container_ids=set())
        compatible = to_json_compatible(value)
    except AgentRunMemoryAwareContractValidationError:
        raise
    except JsonValueValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_builtin_json_types(value: Any, *, active_container_ids: set[int]) -> None:
    if value is None or type(value) in {bool, int, float, str}:
        return
    if type(value) is dict or type(value) is MappingProxyType:
        container_id = id(value)
        if container_id in active_container_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run runtime requirement must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for key, nested_value in value.items():
                if type(key) is not str:
                    raise AgentRunMemoryAwareContractValidationError(
                        "Memory-aware agent run runtime requirement keys must be built-in strings."
                    )
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except AgentRunMemoryAwareContractValidationError:
            raise
        except Exception as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run runtime requirement could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    if type(value) is list or type(value) is FrozenJsonArray:
        container_id = id(value)
        if container_id in active_container_ids:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run contract data must not be cyclic."
            )
        active_container_ids.add(container_id)
        try:
            for nested_value in value:
                _require_builtin_json_types(
                    nested_value,
                    active_container_ids=active_container_ids,
                )
        except AgentRunMemoryAwareContractValidationError:
            raise
        except Exception as exc:
            raise AgentRunMemoryAwareContractValidationError(
                "Memory-aware agent run contract data could not be read."
            ) from exc
        finally:
            active_container_ids.remove(container_id)
        return
    raise AgentRunMemoryAwareContractValidationError(
        "Memory-aware agent run contract values must use exact built-in JSON types."
    )


def _require_json_array(field_name: str, value: Any) -> list[Any]:
    if type(value) is not list:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} must be a JSON array.")
    return value


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} fields are invalid.")


def _require_fixed_text(field_name: str, value: Any, expected: str) -> None:
    if type(value) is not str or value != expected:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is unsupported.")


def _require_fixed_integer(field_name: str, value: Any, expected: int) -> None:
    if type(value) is not int or value != expected:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be exactly integer {expected}."
        )


def _require_identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.") from exc
    if len(encoded) > _MAX_IDENTIFIER_UTF8_BYTES:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    return value


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.") from exc
    if len(encoded) > maximum_utf8_bytes:
        raise AgentRunMemoryAwareContractValidationError(f"{field_name} is invalid.")
    return value


def _require_digest(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        )
    try:
        return validate_scope_digest(value)
    except ScopedPermissionValidationError as exc:
        raise AgentRunMemoryAwareContractValidationError(
            f"{field_name} must be a canonical sha256 digest."
        ) from exc
