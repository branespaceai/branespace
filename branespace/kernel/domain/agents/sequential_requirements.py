"""Host-fixed runtime requirement for the trusted-host sequential agent profile."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, final

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID = "agent.run.sequential.runtime_requirement.v1"
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_VERSION = 1
AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL = (
    "agent.run.sequential.runtime_requirement_digest.v1"
)
AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID = "agent.run.worker_handler.sequential.v1"
AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"
AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST = (
    "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6"
)

AGENT_RUN_SEQUENTIAL_MODEL_ROLE = "agent.run.model_provider"
AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_ROLE = "agent.run.memory_recall_provider"
AGENT_RUN_SEQUENTIAL_MEMORY_OBSERVE_ROLE = "agent.run.memory_observe_provider"
AGENT_RUN_SEQUENTIAL_COMPUTER_ROLE = "agent.run.computer_resource"

CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_RECALL_CONTRACT_ID = "memory.recall.v1"
MEMORY_RECALL_CONTRACT_DIGEST = (
    "sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9"
)
MEMORY_OBSERVE_CONTRACT_ID = "memory.observe.v1"
MEMORY_OBSERVE_CONTRACT_DIGEST = (
    "sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5"
)
CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.computer_resources"
COMPUTER_POSIX_CONTRACT_ID = "computer.execute.trusted_host.posix_argv.v1"
COMPUTER_POSIX_CONTRACT_DIGEST = (
    "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c"
)
COMPUTER_WINDOWS_CONTRACT_ID = "computer.execute.trusted_host.windows_create_process.v1"
COMPUTER_WINDOWS_CONTRACT_DIGEST = (
    "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b"
)


class AgentRunSequentialRequirementValidationError(ValueError):
    """Raised when the host-fixed sequential requirement is not exact."""


def _runtime_requirement_value() -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_ID,
        "schema_version": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "model_role": AGENT_RUN_SEQUENTIAL_MODEL_ROLE,
        "model_contract_steward": CORE_MODELS_CONTRACT_STEWARD_PLUGIN_ID,
        "model_contract_id": MODEL_INFER_CONTRACT_ID,
        "model_contract_digest": MODEL_INFER_CONTRACT_DIGEST,
        "model_minimum_participants": 1,
        "model_maximum_participants": 1,
        "memory_recall_role": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_ROLE,
        "memory_recall_contract_steward": CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID,
        "memory_recall_contract_id": MEMORY_RECALL_CONTRACT_ID,
        "memory_recall_contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
        "memory_recall_minimum_participants": 0,
        "memory_recall_maximum_participants": 1,
        "memory_observe_role": AGENT_RUN_SEQUENTIAL_MEMORY_OBSERVE_ROLE,
        "memory_observe_contract_steward": CORE_MEMORY_CONTRACT_STEWARD_PLUGIN_ID,
        "memory_observe_contract_id": MEMORY_OBSERVE_CONTRACT_ID,
        "memory_observe_contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        "memory_observe_minimum_participants": 0,
        "memory_observe_maximum_participants": 1,
        "memory_modes": ["disabled", "bound"],
        "memory_participant_correlation": "disabled_zero_or_bound_exact_pair",
        "computer_role": AGENT_RUN_SEQUENTIAL_COMPUTER_ROLE,
        "computer_contract_steward": CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID,
        "accepted_computer_contracts": [
            {
                "contract_ordinal": 1,
                "platform_family": "posix",
                "contract_steward_plugin_id": (CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID),
                "contract_id": COMPUTER_POSIX_CONTRACT_ID,
                "contract_digest": COMPUTER_POSIX_CONTRACT_DIGEST,
            },
            {
                "contract_ordinal": 2,
                "platform_family": "windows",
                "contract_steward_plugin_id": (CORE_COMPUTER_CONTRACT_STEWARD_PLUGIN_ID),
                "contract_id": COMPUTER_WINDOWS_CONTRACT_ID,
                "contract_digest": COMPUTER_WINDOWS_CONTRACT_DIGEST,
            },
        ],
        "computer_minimum_participants": 1,
        "computer_maximum_participants": 1,
        "sequential_callbacks": True,
        "maximum_active_callbacks": 1,
        "restart_resumption": "forbidden",
        "provider_selected_routing": "forbidden",
        "child_agents": "forbidden",
        "worker_handler_facet_id": AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    }


_HOST_FIXED_RUNTIME_REQUIREMENT = _runtime_requirement_value()


def validate_agent_run_sequential_runtime_requirement_payload(
    payload: Any,
) -> Mapping[str, Any]:
    try:
        compatible = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement must be an object."
        )
    if compatible != _HOST_FIXED_RUNTIME_REQUIREMENT:
        raise AgentRunSequentialRequirementValidationError(
            "sequential agent runtime requirement does not match the host-fixed profile."
        )
    return freeze_json_like(compatible)


def agent_run_sequential_runtime_requirement_digest(payload: Any) -> str:
    requirement = validate_agent_run_sequential_runtime_requirement_payload(payload)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": AGENT_RUN_SEQUENTIAL_RUNTIME_REQUIREMENT_DIGEST_PROTOCOL,
        "runtime_requirement": requirement,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


@final
class AgentRunSequentialRuntimeRequirementDescriptor:
    """One provider association with the immutable host-authored requirement."""

    __slots__ = ("_digest", "_payload", "_provider_id", "_provider_plugin_id")

    def __init__(self, *, provider_id: str, provider_plugin_id: str) -> None:
        self._provider_id = _require_non_empty("provider_id", provider_id)
        self._provider_plugin_id = _require_non_empty("provider_plugin_id", provider_plugin_id)
        self._payload = validate_agent_run_sequential_runtime_requirement_payload(
            _HOST_FIXED_RUNTIME_REQUIREMENT
        )
        self._digest = agent_run_sequential_runtime_requirement_digest(self._payload)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self._provider_plugin_id

    @property
    def execution_profile(self) -> str:
        return AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return self._digest

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is AgentRunSequentialRuntimeRequirementDescriptor
            and self.provider_id == other.provider_id
            and self.provider_plugin_id == other.provider_plugin_id
            and self.payload == other.payload
            and self.digest == other.digest
        )

    def __hash__(self) -> int:
        return hash((self.provider_id, self.provider_plugin_id, self.digest))


def _require_non_empty(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise AgentRunSequentialRequirementValidationError(
            f"{field_name} must be a non-empty string."
        )
    return value
