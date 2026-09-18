from __future__ import annotations

from collections.abc import Mapping
from dataclasses import (
    dataclass,
    field,
)
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BASE_BLOCK_REGISTRATION_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_ACCEPTED_BOUND_RECALL_CALLBACK_ATTEMPTS,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_FIELDS,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AgentRunMemoryAwareContractValidationError,
    _json_object,
    _require_exact_fields,
    _require_fixed_integer,
    _require_fixed_text,
    _require_identifier,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_PROVIDER_ROLE,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.json_values import freeze_json_like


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
