"""Inert single-Move binding identity, separate from executable node readiness."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunAuthorityScope,
    AgentRunBinding,
    AgentRunInitiator,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    MANAGED_AGENT_RUN_INITIATOR_KIND,
    ManagedAgentRunOrigin,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope


@dataclass(frozen=True, slots=True)
class AgentRunBindingFacts:
    """Validated identities, not proof of current grants, enrollment or readiness."""

    initiator: AgentRunInitiator
    binding: AgentRunBinding
    authority_scope: AgentRunAuthorityScope
    model_authority_scope: ModelInferenceAuthorityScope

    def __post_init__(self):
        if (
            type(self.initiator) is not AgentRunInitiator
            or type(self.binding) is not AgentRunBinding
            or type(self.authority_scope) is not AgentRunAuthorityScope
            or type(self.model_authority_scope) is not ModelInferenceAuthorityScope
        ):
            raise AgentRunContractValidationError("agent binding fact types are invalid.")
        expected = AgentRunAuthorityScope.from_parts(
            agent_provider_id=self.agent_provider_id,
            agent_provider_plugin_id=self.agent_provider_plugin_id,
            model_authority_scope=self.model_authority_scope,
            binding=self.binding,
            execution_profile=self.execution_profile,
        )
        if expected != self.authority_scope:
            raise AgentRunContractValidationError("agent binding authority facts differ.")
        if self.initiator.kind == MANAGED_AGENT_RUN_INITIATOR_KIND:
            origin = ManagedAgentRunOrigin.from_payload(self.initiator.payload["managed"])
            origin.require_operation(
                operation_id=origin.operation_id, execution_profile=self.execution_profile
            )

    @property
    def caller_plugin_id(self) -> str | None:
        return self.initiator.caller_plugin_id

    @property
    def agent_provider_id(self) -> str:
        return self.binding.payload["agent_provider"]["provider_id"]

    @property
    def agent_provider_plugin_id(self) -> str:
        return self.binding.payload["agent_provider"]["provider_plugin_id"]

    @property
    def model_provider_id(self) -> str:
        return self.binding.payload["model_provider"]["provider_id"]

    @property
    def model_provider_plugin_id(self) -> str:
        return self.binding.payload["model_provider"]["provider_plugin_id"]

    @property
    def selected_model_id(self) -> str:
        return self.binding.payload["selected_model_id"]

    @property
    def execution_profile(self) -> str:
        return self.binding.payload["execution_profile"]
