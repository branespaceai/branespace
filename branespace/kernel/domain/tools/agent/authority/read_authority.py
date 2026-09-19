"""Exact pre-Run authority for ordinary typed reads, independent of Agent use."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

_FIELDS = CONNECTION_COMMITMENT_FIELDS | {
    "capability_name",
    "projection_id",
    "provider_id",
    "provider_plugin_id",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "contract_steward_plugin_id",
    "contract_id",
    "contract_digest",
    "steward_activated_manifest_digest",
    "steward_runtime_artifact_revision",
    "request_projection_digest",
    "response_projection_digest",
    "agent_tool_contract_policy_digest",
    "agent_tool_policy_digest",
    "effective_policy",
    "authentication_class",
}


@dataclass(frozen=True, slots=True, repr=False, init=False)
class TypedToolReadAuthorityScope:
    schema_id: ClassVar[str] = "agent.tool.read.authority_scope.v1"
    payload: Mapping[str, Any]

    def __init__(self, binding: SavedToolBinding):
        if type(binding) is not SavedToolBinding:
            raise AgentToolContractValidationError("typed_read_scope_invalid")
        value = binding.payload
        policy = value["effective_policy"]
        oauth = value["authentication_class"] == "oauth_bearer"
        if (
            value["source_class"] != "typed_capability"
            or value["authentication_class"] not in {"none", "oauth_bearer"}
            or policy["effect_floor"] != "read_only"
            or policy["settlement_evidence_class"] != "contract_typed"
            or policy["result_custody_class"] != "typed_private"
            or policy["result_limit_class"] != "bounded_closed_json"
            or policy["data_egress_floor"] != ("external_provider" if oauth else "none")
            or policy["network_policy_class"] != "none"
        ):
            raise AgentToolContractValidationError("typed_read_scope_ineligible")
        object.__setattr__(
            self,
            "payload",
            bounded_json_value({"schema_version": 1} | {key: value[key] for key in _FIELDS}),
        )

    @property
    def digest(self):
        return scoped_authority_scope_digest(self.payload)
