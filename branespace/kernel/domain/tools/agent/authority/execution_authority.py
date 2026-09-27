"""Exact authority for opt-in typed execution contexts; old read scopes stay immutable."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError


@dataclass(frozen=True, slots=True, repr=False, init=False)
class TypedToolExecutionAuthorityScope:
    schema_id: ClassVar[str] = "agent.tool.execution.authority_scope.v1"
    payload: Mapping[str, Any]

    def __init__(self, binding: SavedToolBinding):
        if type(binding) is not SavedToolBinding:
            raise AgentToolContractValidationError("typed_execution_scope_invalid")
        value = binding.payload
        policy = value["effective_policy"]
        if (
            value["schema_id"] != "agent.tool.binding.v2"
            or value["source_class"] != "typed_capability"
            or value["authentication_class"] != "none"
            or policy["settlement_evidence_class"] != "contract_typed"
            or policy["result_custody_class"] != "typed_private"
            or policy["result_limit_class"] != "bounded_closed_json"
            or policy["data_egress_floor"] not in {"none", "external_provider"}
            or not value["host_service_bindings"]
            and policy["data_egress_floor"] != "none"
            or policy["network_policy_class"] != "none"
        ):
            raise AgentToolContractValidationError("typed_execution_scope_ineligible")
        object.__setattr__(
            self,
            "payload",
            bounded_json_value(
                {
                    "schema_version": 1,
                    "saved_tool_binding_digest": binding.digest,
                    "execution_context_digest": value["execution_context_digest"],
                    "host_service_bindings": value["host_service_bindings"],
                    "effective_policy": policy,
                }
            ),
        )

    @property
    def digest(self):
        return scoped_authority_scope_digest(self.payload)
