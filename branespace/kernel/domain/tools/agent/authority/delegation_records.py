"""Canonical, content-free publication of an initially approved read allowance."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    _HMAC_PATTERN,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolDelegationAllowance
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
)

TOOL_DELEGATION_PUBLISHED_EVENT = "kernel.agent_tool.delegation.published"
_FIELDS = frozenset(
    {
        "schema_version",
        "allowance_id",
        "initial_challenge_id",
        "initial_plan_commitment",
        "job_id",
        "run_id",
        "agent_binding_digest",
        "allowance",
        "allowance_digest",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class ToolDelegationPublication:
    payload: Mapping

    def __post_init__(self):
        try:
            value = bounded_json_value(self.payload, maximum_bytes=24_576)
            if (
                not isinstance(value, Mapping)
                or set(value) != _FIELDS
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
            ):
                raise ValueError
            for name in ("allowance_id", "initial_challenge_id", "job_id", "run_id"):
                require_correlation_id(value[name])
            require_digest(value["agent_binding_digest"])
            if type(value["initial_plan_commitment"]) is not str or not _HMAC_PATTERN.fullmatch(
                value["initial_plan_commitment"]
            ):
                raise ValueError
            allowance = ToolDelegationAllowance(value["allowance"])
            if (
                allowance.digest != value["allowance_digest"]
                or allowance.payload["nonce"] != value["allowance_id"]
            ):
                raise ValueError
            object.__setattr__(self, "payload", value)
        except Exception:
            raise AgentToolContractValidationError("tool_delegation_publication_invalid") from None

    @property
    def allowance(self):
        return ToolDelegationAllowance(self.payload["allowance"])

    def require_operation(self, approval):
        value, allowance = self.payload, self.allowance.payload
        operation = approval.payload
        if (
            not approval.delegated
            or any(operation[name] != value[name] for name in ("job_id", "run_id"))
            or any(
                operation[name] != allowance[name]
                for name in (
                    "execution_profile",
                    "saved_profile_tool_binding_set_digest",
                    "saved_profile_tool_binding_digest",
                    "effect_class",
                    "data_egress_class",
                    "presenter_origin",
                    "presenter_decision_proof_digest",
                )
            )
            or (
                operation["delegation_allowance_id"] != value["allowance_id"]
                or operation["delegation_allowance_digest"] != self.allowance.digest
                or operation["canonical_request_digest"] not in allowance["request_commitments"]
                or operation["issued_at"] < allowance["issued_at"]
                or operation["deadline"] > allowance["deadline"]
            )
        ):
            raise AgentToolContractValidationError("tool_delegation_operation_mismatch")
