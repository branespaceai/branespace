"""Content-free Run-affine leaf requirements, separate from dispatch approval."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.remote.invocation import MCP_TOOL_INVOKE_CONTRACT_DIGEST

LEAF_CONSUMER_REQUIREMENT_SCHEMA_ID = "agent.run.tool_leaf_consumer_requirement.v1"
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "job_id",
        "run_id",
        "worker_generation",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_plugin_version",
        "agent_activated_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_worker_facet_digest",
        "saved_profile_tool_binding_set_digest",
        "saved_profile_tool_binding_digest",
        "capability_name",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "source_class",
    }
)
_AGENT_FIELDS = frozenset(
    {
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_plugin_version",
        "agent_activated_manifest_digest",
        "agent_runtime_artifact_revision",
        "agent_worker_facet_digest",
    }
)


def _invalid() -> None:
    raise AgentToolContractValidationError("tool_leaf_requirement_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class ToolLeafConsumerRequirement:
    """Evidence created by the host after current grants and a worker bind exist.

    Parsing alone grants nothing. Only the dedicated coordinator may substitute
    this value for a static leaf requirement, after matching its live Run and
    all independently current authority, contract and provider evidence.
    """

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=8192)
        if not isinstance(value, Mapping) or set(value) != _FIELDS:
            _invalid()
        if (
            value["schema_id"] != LEAF_CONSUMER_REQUIREMENT_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            _invalid()
        if value["execution_profile"] not in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
            _invalid()
        for field in ("job_id", "run_id", "worker_generation"):
            require_correlation_id(value[field])
        for field in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "capability_name",
            "contract_steward_plugin_id",
            "contract_id",
        ):
            require_identifier(value[field], versioned=field == "contract_id")
        for field, item in value.items():
            if field.endswith("digest") or field == "agent_runtime_artifact_revision":
                require_digest(item)
        version = bounded_text(value["agent_plugin_version"], 127, minimum=1)
        if version != version.strip() or value["source_class"] not in (
            "typed_capability",
            "remote_mcp",
        ):
            _invalid()
        if (
            not value["contract_id"].startswith(value["capability_name"] + ".")
            or value["capability_name"] == "agent.run.tool_use"
        ):
            _invalid()
        if value["source_class"] == "remote_mcp" and (
            value["capability_name"],
            value["contract_steward_plugin_id"],
            value["contract_id"],
            value["contract_digest"],
        ) != (
            "mcp.tool.invoke",
            "ai.branespace.core.tools",
            "mcp.tool.invoke.v1",
            MCP_TOOL_INVOKE_CONTRACT_DIGEST,
        ):
            _invalid()
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_bound_run(
        cls,
        *,
        bindings: SavedToolBindingSet,
        binding_id: str,
        execution_profile: str,
        job_id: str,
        run_id: str,
        worker_generation: str,
        agent_release: Mapping[str, Any],
    ) -> ToolLeafConsumerRequirement:
        return cls.for_bound_run(
            bindings=bindings,
            binding_ids=(binding_id,),
            execution_profile=execution_profile,
            job_id=job_id,
            run_id=run_id,
            worker_generation=worker_generation,
            agent_release=agent_release,
        )[0]

    @classmethod
    def for_bound_run(
        cls,
        *,
        bindings,
        binding_ids,
        execution_profile,
        job_id,
        run_id,
        worker_generation,
        agent_release,
    ):
        if (
            type(bindings) is not SavedToolBindingSet
            or not isinstance(agent_release, Mapping)
            or set(agent_release) != _AGENT_FIELDS
            or type(binding_ids) is not tuple
        ):
            _invalid()
        by_id = {item.payload["binding_id"]: item for item in bindings.bindings}
        if len(by_id) != len(bindings.bindings) or any(key not in by_id for key in binding_ids):
            _invalid()
        set_digest = bindings.digest
        return tuple(
            cls(
                {
                    "schema_id": LEAF_CONSUMER_REQUIREMENT_SCHEMA_ID,
                    "schema_version": 1,
                    "execution_profile": execution_profile,
                    "job_id": job_id,
                    "run_id": run_id,
                    "worker_generation": worker_generation,
                    **agent_release,
                    "saved_profile_tool_binding_set_digest": set_digest,
                    "saved_profile_tool_binding_digest": binding.digest,
                    **{
                        key: binding.payload[key]
                        for key in (
                            "capability_name",
                            "contract_steward_plugin_id",
                            "contract_id",
                            "contract_digest",
                            "source_class",
                        )
                    },
                }
            )
            for binding in (by_id[key] for key in binding_ids)
        )

    @property
    def digest(self) -> str:
        return tool_value_digest(LEAF_CONSUMER_REQUIREMENT_SCHEMA_ID, self.payload)

    def require_same_run(
        self,
        *,
        job_id: str,
        run_id: str,
        worker_generation: str,
        caller_plugin_id: str,
        bindings: SavedToolBindingSet,
        execution_profile: str,
        agent_release: Mapping[str, Any],
    ) -> None:
        if (
            not isinstance(agent_release, Mapping)
            or set(agent_release) != _AGENT_FIELDS
            or any(self.payload[key] != agent_release[key] for key in _AGENT_FIELDS)
            or self.payload["execution_profile"] != execution_profile
        ):
            _invalid()
        if type(bindings) is not SavedToolBindingSet or (
            self.payload["job_id"],
            self.payload["run_id"],
            self.payload["worker_generation"],
            self.payload["agent_provider_plugin_id"],
            self.payload["saved_profile_tool_binding_set_digest"],
        ) != (job_id, run_id, worker_generation, caller_plugin_id, bindings.digest):
            _invalid()
        matches = [
            item
            for item in bindings.bindings
            if item.digest == self.payload["saved_profile_tool_binding_digest"]
        ]
        if len(matches) != 1 or any(
            self.payload[key] != matches[0].payload[key]
            for key in (
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "source_class",
            )
        ):
            _invalid()
