"""Closed Agent-use policy values; declarations confer no capability authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Never

from branespace.kernel.domain.agent_tools.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
)
from branespace.kernel.domain.remote_tools.catalog import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
)
from branespace.kernel.domain.remote_tools.invocation import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
)

CONTRACT_POLICY_SCHEMA_ID = "agent.tool.contract_policy.v1"
PROVIDER_POLICY_SCHEMA_ID = "agent.tool.policy.v1"
RISK_ORDER = ("low", "medium", "high", "critical")
EFFECT_ORDER = ("read_only", "idempotent_write", "non_idempotent_write", "unclassified_external")
POLICY_CHOICES = MappingProxyType(
    {
        "effect_floor": EFFECT_ORDER,
        "data_egress_floor": MODEL_INFER_DATA_EGRESS_CLASSES,
        "result_custody_class": ("typed_private", "untrusted_external"),
        "result_limit_class": ("bounded_closed_json", "bounded_text_and_canonical_json"),
        "settlement_evidence_class": ("contract_typed", "unclassified_remote"),
        "retry_class": ("none", "pre_dispatch_only"),
        "network_policy_class": ("none", "remote_mcp_strict"),
        "approval_class": ("persistent_exact_source", "persistent_exact_tool"),
        "operation_approval_class": ("none", "run_delegated", "per_operation"),
    }
)
_COORDINATES = frozenset(
    {"capability_name", "contract_steward_plugin_id", "contract_id", "contract_digest"}
)
_BASE_FIELDS = _COORDINATES | {"schema_id", "schema_version"} | POLICY_CHOICES.keys()
_CONTRACT_FIELDS = _BASE_FIELDS | {"request_projection_digest", "response_projection_digest"}
_PROVIDER_FIELDS = _BASE_FIELDS | {
    "provider_id",
    "provider_plugin_id",
    "contract_policy_digest",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "source_class",
    "risk_floor",
}
_CATEGORICAL = frozenset(POLICY_CHOICES) - {"effect_floor", "retry_class"}
_REMOTE_CONTRACTS = {
    "mcp.catalog.read": ("mcp.catalog.read.v1", MCP_CATALOG_READ_CONTRACT_DIGEST),
    "mcp.tool.invoke": ("mcp.tool.invoke.v1", MCP_TOOL_INVOKE_CONTRACT_DIGEST),
}


def _invalid() -> Never:
    raise AgentToolContractValidationError("tool_policy_invalid")


def _record(value: Any, schema_id: str, fields: frozenset[str]) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=16_384)
    if not isinstance(value, Mapping) or set(value) != fields:
        _invalid()
    if (
        value["schema_id"] != schema_id
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        _invalid()
    for field in fields - {"schema_version", "contract_policy_digest"}:
        bounded_text(value[field], 255, minimum=1)
        if field.endswith("digest") or field == "runtime_artifact_revision":
            require_digest(value[field])
    for field, choices in POLICY_CHOICES.items():
        if value[field] not in choices:
            _invalid()
    for key in _COORDINATES - {"contract_digest"}:
        require_identifier(value[key], versioned=key == "contract_id")
    for key in ("provider_id", "provider_plugin_id"):
        if key in fields:
            require_identifier(value[key])
    if not value["contract_id"].startswith(value["capability_name"] + "."):
        _invalid()
    return value


def _typed_operation_policy(value: Mapping[str, Any]) -> None:
    operation = value["operation_approval_class"]
    if operation == "none" or (
        operation == "run_delegated" and value["effect_floor"] != "read_only"
    ):
        _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolContractPolicy:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = _record(self.payload, CONTRACT_POLICY_SCHEMA_ID, _CONTRACT_FIELDS)
        _typed_operation_policy(value)
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(CONTRACT_POLICY_SCHEMA_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolProviderPolicy:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = _record(self.payload, PROVIDER_POLICY_SCHEMA_ID, _PROVIDER_FIELDS)
        if (
            value["source_class"] not in ("typed_capability", "remote_mcp")
            or value["risk_floor"] not in RISK_ORDER
        ):
            _invalid()
        if value["source_class"] == "typed_capability":
            require_digest(value["contract_policy_digest"])
            _typed_operation_policy(value)
        elif value["contract_policy_digest"] is not None:
            _invalid()
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_registration(
        cls,
        declaration: Mapping[str, Any],
        *,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
    ) -> AgentToolProviderPolicy:
        """Only the host supplies release coordinates, never a plugin declaration."""
        declaration = bounded_json_value(declaration, maximum_bytes=16_384)
        if not isinstance(declaration, Mapping) or set(declaration) != _PROVIDER_FIELDS - {
            "activated_manifest_digest",
            "runtime_artifact_revision",
        }:
            _invalid()
        return cls(
            dict(declaration)
            | {
                "activated_manifest_digest": activated_manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
            }
        )

    @property
    def digest(self) -> str:
        return tool_value_digest(PROVIDER_POLICY_SCHEMA_ID, self.payload)


def remote_tool_policy_floor(capability_name: str) -> Mapping[str, str]:
    """Host-fixed capability-specific floors, independent of catalog annotations."""
    if capability_name not in _REMOTE_CONTRACTS:
        _invalid()
    catalog = capability_name == "mcp.catalog.read"
    return bounded_json_value(
        {
            "risk_floor": "high" if catalog else "critical",
            "effect_floor": "read_only" if catalog else "unclassified_external",
            "data_egress_floor": "external_provider",
            "result_custody_class": "untrusted_external",
            "result_limit_class": "bounded_closed_json"
            if catalog
            else "bounded_text_and_canonical_json",
            "settlement_evidence_class": "contract_typed" if catalog else "unclassified_remote",
            "retry_class": "pre_dispatch_only",
            "network_policy_class": "remote_mcp_strict",
            "approval_class": "persistent_exact_source" if catalog else "persistent_exact_tool",
            "operation_approval_class": "none" if catalog else "per_operation",
        }
    )


def combine_agent_tool_policy(
    provider: AgentToolProviderPolicy,
    *,
    active_provider_risk: str,
    contract: AgentToolContractPolicy | None,
    host_risk_floor: str = "low",
    host_effect_floor: str = "read_only",
    host_retry_class: str = "pre_dispatch_only",
) -> Mapping[str, str]:
    """Pure policy intersection; the caller must separately prove current registration and grants."""
    if type(provider) is not AgentToolProviderPolicy:
        _invalid()
    value = provider.payload
    if (
        active_provider_risk not in RISK_ORDER
        or host_risk_floor not in RISK_ORDER
        or host_effect_floor not in EFFECT_ORDER
        or host_retry_class not in POLICY_CHOICES["retry_class"]
    ):
        _invalid()
    if RISK_ORDER.index(value["risk_floor"]) < RISK_ORDER.index(active_provider_risk):
        _invalid()
    if value["source_class"] == "typed_capability":
        if (
            type(contract) is not AgentToolContractPolicy
            or value["contract_policy_digest"] != contract.digest
        ):
            _invalid()
        if any(value[key] != contract.payload[key] for key in _COORDINATES):
            _invalid()
        base = contract.payload
        base_risk = active_provider_risk
    else:
        if contract is not None or value["capability_name"] not in _REMOTE_CONTRACTS:
            _invalid()
        contract_id, contract_digest = _REMOTE_CONTRACTS[value["capability_name"]]
        if (
            value["contract_steward_plugin_id"],
            value["contract_id"],
            value["contract_digest"],
        ) != ("ai.branespace.core.tools", contract_id, contract_digest):
            _invalid()
        base = remote_tool_policy_floor(value["capability_name"])
        base_risk = base["risk_floor"]
        if RISK_ORDER.index(value["risk_floor"]) < RISK_ORDER.index(base_risk):
            _invalid()
    if EFFECT_ORDER.index(value["effect_floor"]) < EFFECT_ORDER.index(base["effect_floor"]):
        _invalid()
    if base["retry_class"] == "none" and value["retry_class"] != "none":
        _invalid()
    if any(value[field] != base[field] for field in _CATEGORICAL):
        _invalid()
    result = {field: value[field] for field in POLICY_CHOICES}
    result["risk_floor"] = max(
        (base_risk, active_provider_risk, value["risk_floor"], host_risk_floor),
        key=RISK_ORDER.index,
    )
    result["effect_floor"] = max((value["effect_floor"], host_effect_floor), key=EFFECT_ORDER.index)
    if host_retry_class == "none":
        result["retry_class"] = "none"
    if (
        result["operation_approval_class"] == "run_delegated"
        and result["effect_floor"] != "read_only"
    ):
        _invalid()
    return bounded_json_value(result)
