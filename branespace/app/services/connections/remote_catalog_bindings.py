"""Scope-free remote Profile candidates from current admitted catalog custody."""

from __future__ import annotations

import uuid

from branespace.app.services.agent_tools.function_tool_preparation import resolve_remote_tool_client
from branespace.app.services.connections.remote_catalog_discovery import RemoteCatalogDiscovery
from branespace.kernel.domain.agent_tools.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.agent_tools.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
)
from branespace.kernel.domain.agent_tools.definitions import AgentToolDefinition
from branespace.kernel.domain.agent_tools.json_values import parse_bounded_json
from branespace.kernel.domain.agent_tools.policy import combine_agent_tool_policy
from branespace.kernel.domain.remote_tools.catalog import MAX_CATALOG_BYTES


def remote_catalog_bindings(
    catalog: RemoteCatalogDiscovery,
    *,
    operation_ids: tuple[str, ...],
    snapshot_id: str,
    model_compatibility_digest: str,
    model_options_observation_digest: str,
    maximum_options: int,
) -> tuple[SavedToolBinding, ...]:
    if type(catalog) is not RemoteCatalogDiscovery or type(operation_ids) is not tuple:
        raise ValueError
    sources, bindings = set(), []
    for operation_id in operation_ids:
        observation, revision = catalog._binding_observation(operation_id)
        selection, generation = (
            observation.requirement.selection,
            observation.requirement.generation,
        )
        source_key = (
            selection.source_binding.digest,
            selection.client_binding.digest,
            selection.connection_binding_digest,
        )
        if (
            source_key in sources
            or selection.endpoint_projection.payload["authentication_class"] != "none"
        ):
            raise ValueError
        sources.add(source_key)
        client = resolve_remote_tool_client(
            generation,
            client_id=selection.client_binding.payload["client_id"],
            connection_type_id=selection.client_binding.payload["connection_type_id"],
        )
        if client.binding != selection.client_binding:
            raise ValueError
        value = client.binding.payload
        provider = next(
            item
            for item in generation.active_capabilities.descriptors_for("mcp.tool.invoke")
            if item.provider_id == value["invoke_provider_id"]
        )
        policy = next(
            item
            for item in client.owner.policies
            if item.digest == value["invoke_agent_tool_policy_digest"]
        )
        effective = combine_agent_tool_policy(
            policy, active_provider_risk=provider.risk_class, contract=None
        )
        response = observation.result.response.payload
        definitions = parse_bounded_json(
            response["catalog_canonical_json"],
            maximum_bytes=MAX_CATALOG_BYTES,
            require_canonical=True,
        )
        if len(bindings) + len(definitions) > maximum_options:
            raise ValueError
        for observed in definitions:
            definition = AgentToolDefinition.create(
                tool_alias="tool_0001",
                public_name=observed["public_name"],
                public_description=observed["public_description"],
                arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                    observed["arguments_schema_canonical_json"]
                ),
            )
            bindings.append(
                SavedToolBinding(
                    {
                        "schema_id": "agent.tool.binding.v1",
                        "schema_version": 1,
                        "binding_id": str(
                            uuid.uuid5(
                                uuid.UUID(snapshot_id),
                                "remote_mcp/" + operation_id + "/" + observed["remote_tool_id"],
                            )
                        ),
                        "ordinal": 1,
                        "source_class": "remote_mcp",
                        "source_id": selection.source_binding.payload["source_id"],
                        "remote_source_binding_digest": selection.source_binding.digest,
                        "remote_client_binding_digest": selection.client_binding.digest,
                        "remote_tool_id": observed["remote_tool_id"],
                        "remote_client_options_snapshot_id": selection.remote_client_options_snapshot_id,
                        "provider_id": provider.provider_id,
                        "provider_plugin_id": provider.provider_plugin_id,
                        "capability_name": "mcp.tool.invoke",
                        "contract_steward_plugin_id": "ai.branespace.core.tools",
                        "contract_id": value["invoke_contract_id"],
                        "contract_digest": value["invoke_contract_digest"],
                        "activated_manifest_digest": client.owner.activated_manifest_digest,
                        "runtime_artifact_revision": client.owner.runtime_artifact_revision,
                        **{
                            key: item
                            for key, item in definition.payload.items()
                            if key != "tool_alias"
                        },
                        "effective_policy": effective,
                        "agent_tool_policy_digest": policy.digest,
                        "authentication_class": "none",
                        "remote_endpoint_projection_digest": selection.endpoint_projection.digest,
                        "endpoint_digest": selection.endpoint_projection.endpoint_digest,
                        "observed_catalog_digest": response["observed_catalog_digest"],
                        "observed_catalog_revision": revision,
                        "observed_remote_definition_digest": observed["definition_digest"],
                        "model_tool_compatibility_digest": model_compatibility_digest,
                        "model_options_observation_digest": model_options_observation_digest,
                        "tool_options_snapshot_id": snapshot_id,
                        **dict.fromkeys(
                            CONNECTION_COMMITMENT_FIELDS - {"connection_binding_digest"}
                        ),
                        "connection_binding_digest": selection.connection_binding_digest,
                        **dict.fromkeys(
                            (
                                "projection_id",
                                "request_projection_digest",
                                "response_projection_digest",
                                "agent_tool_contract_policy_digest",
                                "steward_activated_manifest_digest",
                                "steward_runtime_artifact_revision",
                                "result_schema_digest",
                                "result_schema_canonical_json",
                            )
                        ),
                    }
                )
            )
    return tuple(bindings)
