"""Scope-free remote Profile candidates from current admitted catalog custody."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from branespace.app.services.agent_tools.function_tool_preparation import resolve_remote_tool_client
from branespace.app.services.connections.remote_catalog_discovery import RemoteCatalogDiscovery
from branespace.app.services.plugin_runtime.dtos import ProviderHandlerReference
from branespace.app.services.plugin_runtime.queries import (
    _ExactProviderRuntimeRouteSeal,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.kernel.domain.agent_tools.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.agent_tools.authority import McpAuthorityScope
from branespace.kernel.domain.agent_tools.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.agent_tools.definitions import AgentToolDefinition
from branespace.kernel.domain.agent_tools.json_values import parse_bounded_json
from branespace.kernel.domain.agent_tools.policy import combine_agent_tool_policy
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.remote_tools.catalog import MAX_CATALOG_BYTES


@dataclass(frozen=True, slots=True)
class RemoteCatalogToolOrigin:
    binding_id: str
    catalog_operation_id: str
    connection_id: str


@dataclass(frozen=True, slots=True)
class RemoteCatalogBindingChoices:
    bindings: tuple[SavedToolBinding, ...]
    origins: tuple[RemoteCatalogToolOrigin, ...]


def remote_catalog_bindings(
    catalog: RemoteCatalogDiscovery,
    *,
    operation_ids: tuple[str, ...],
    snapshot_id: str,
    model_compatibility_digest: str,
    model_options_observation_digest: str,
    maximum_options: int,
) -> tuple[SavedToolBinding, ...]:
    return remote_catalog_binding_choices(
        catalog,
        operation_ids=operation_ids,
        snapshot_id=snapshot_id,
        model_compatibility_digest=model_compatibility_digest,
        model_options_observation_digest=model_options_observation_digest,
        maximum_options=maximum_options,
    ).bindings


def remote_catalog_binding_choices(
    catalog: RemoteCatalogDiscovery,
    *,
    operation_ids: tuple[str, ...],
    snapshot_id: str,
    model_compatibility_digest: str,
    model_options_observation_digest: str,
    maximum_options: int,
) -> RemoteCatalogBindingChoices:
    if type(catalog) is not RemoteCatalogDiscovery or type(operation_ids) is not tuple:
        raise ValueError
    sources, bindings, origins = set(), [], []
    for operation_id in operation_ids:
        observation, revision = catalog._binding_observation(operation_id, maintenance=True)
        selection, generation = (
            observation.requirement.selection,
            observation.requirement.generation,
        )
        source_key = (
            selection.source_binding.digest,
            selection.client_binding.digest,
            selection.connection_binding_digest,
        )
        authentication = selection.endpoint_projection.payload["authentication_class"]
        if source_key in sources or authentication not in {"none", "static_bearer", "oauth_bearer"}:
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
                        "authentication_class": authentication,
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
                        **{
                            key: observation.requirement.authority.payload.get(key)
                            for key in CONNECTION_COMMITMENT_FIELDS
                        },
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
            origins.append(
                RemoteCatalogToolOrigin(
                    bindings[-1].payload["binding_id"],
                    operation_id,
                    selection.connection_id,
                )
            )
    return RemoteCatalogBindingChoices(tuple(bindings), tuple(origins))


@dataclass(frozen=True, slots=True, repr=False)
class PreparedRemoteFunctionTool:
    """Exact current metadata and handler custody, with no invocation authority."""

    binding: SavedToolBinding
    handler: ProviderHandlerReference
    _operation_id: str
    _catalog: RemoteCatalogDiscovery = field(compare=False)
    _route: _ExactProviderRuntimeRouteSeal = field(compare=False)
    _cutoff_ns: int = field(compare=False)

    def require_current(self) -> None:
        try:
            self._binding_observation(maintenance=True)
            self._require_route_current()
        except Exception:
            raise RemoteFunctionToolUnavailable("remote_tool_preparation_unavailable") from None

    def _binding_observation(self, *, maintenance=False):
        value = self.binding.payload
        item = self._catalog._saved_binding_observation_at(
            value["observed_catalog_revision"],
            value["remote_client_options_snapshot_id"],
            maintenance=maintenance,
        )
        if (
            item.journal.record.payload["operation_id"] != self._operation_id
            or item.generation is not self._route._runtime_snapshot
            or time.monotonic_ns() >= self._cutoff_ns
        ):
            raise ValueError
        return item

    def _require_route_current(self) -> None:
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=self._route._runtime_snapshot, seal=self._route
        )

    @property
    def authority_scope(self) -> McpAuthorityScope:
        return remote_tool_invocation_scope(self.binding)


def remote_tool_invocation_scope(binding: SavedToolBinding) -> McpAuthorityScope:
    """Derive fixed historical leaf metadata without consulting a provider or granting it."""
    if type(binding) is not SavedToolBinding or binding.payload["source_class"] != "remote_mcp":
        raise ValueError("remote_tool_binding_invalid")
    value = binding.payload
    return McpAuthorityScope(
        "mcp.tool.invoke.authority_scope.v1",
        {
            "schema_version": 1,
            "provider": {
                key: value[key]
                for key in (
                    "provider_id",
                    "provider_plugin_id",
                    "activated_manifest_digest",
                    "runtime_artifact_revision",
                    "contract_steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                )
            },
            "remote_source_id": value["source_id"],
            **{
                key: value[key]
                for key in (
                    "remote_client_binding_digest",
                    "remote_source_binding_digest",
                    "endpoint_digest",
                    "observed_catalog_digest",
                    "remote_tool_id",
                    "definition_digest",
                    "arguments_schema_digest",
                    "result_schema_digest",
                    "agent_tool_policy_digest",
                )
            },
            **{
                key: value[key]
                for key in CONNECTION_COMMITMENT_FIELDS
                - {
                    "oauth_protected_resource_compatibility_digest",
                    "oauth_protected_resource_network_policy_digest",
                }
            },
            "network_policy_class": value["effective_policy"]["network_policy_class"],
            "data_egress_class": value["effective_policy"]["data_egress_floor"],
            "effect_class": value["effective_policy"]["effect_floor"],
        },
    )


class RemoteFunctionToolUnavailable(RuntimeError):
    """Fixed metadata-preparation failure; never a remote effect outcome."""


def prepare_remote_function_tools(
    *, catalog: RemoteCatalogDiscovery | None, bindings: SavedToolBindingSet, home, roots, mounted
) -> tuple[PreparedRemoteFunctionTool, ...]:
    """Validate saved remote selections in bounded catalog groups; perform no effects."""
    try:
        return _prepare_remote_tools(catalog, bindings, home, roots, mounted)
    except Exception:
        raise RemoteFunctionToolUnavailable("remote_tool_preparation_unavailable") from None


def _prepare_remote_tools(catalog, bindings, home, roots, mounted):
    if type(bindings) is not SavedToolBindingSet:
        raise ValueError
    selected = tuple(
        item for item in bindings.bindings if item.payload["source_class"] == "remote_mcp"
    )
    if not selected:
        return ()
    if (
        type(catalog) is not RemoteCatalogDiscovery
        or catalog._authority._home != home
        or catalog._authority._roots != roots
        or catalog._mounted is not mounted
    ):
        raise ValueError
    observations, prepared = {}, []
    for binding in selected:
        value = binding.payload
        revision = value["observed_catalog_revision"]
        key = (revision, value["remote_client_options_snapshot_id"])
        if key not in observations:
            observations[key] = catalog._saved_binding_observation_at(
                revision, key[1], maintenance=True
            )
        observation = observations[key]
        _require_saved_binding_metadata(binding, observation)
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=observation.generation,
            **{
                key: value[key]
                for key in (
                    "provider_id",
                    "provider_plugin_id",
                    "capability_name",
                    "contract_steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                )
            },
            risk_class=RiskClass(value["effective_policy"]["risk_floor"]),
            require_context=True,
        )
        prepared.append(
            PreparedRemoteFunctionTool(
                binding,
                route._handler,
                observation.journal.record.payload["operation_id"],
                catalog,
                route,
                observation.cutoff_ns,
            )
        )
    return tuple(prepared)


def _require_saved_binding_metadata(binding, observation):
    """The canonical Profile owns its selected definition; current metadata must match."""
    value, selected = binding.payload, observation.selection
    operation_id = observation.journal.record.payload["operation_id"]
    client = resolve_remote_tool_client(
        observation.generation,
        client_id=selected.client_binding.payload["client_id"],
        connection_type_id=selected.client_binding.payload["connection_type_id"],
    )
    if client.binding != selected.client_binding:
        raise ValueError
    coordinates = client.binding.payload
    provider = next(
        item
        for item in observation.generation.active_capabilities.descriptors_for("mcp.tool.invoke")
        if item.provider_id == coordinates["invoke_provider_id"]
    )
    policy = next(
        item
        for item in client.owner.policies
        if item.digest == coordinates["invoke_agent_tool_policy_digest"]
    )
    expected = {
        "binding_id": str(
            uuid.uuid5(
                uuid.UUID(value["tool_options_snapshot_id"]),
                "remote_mcp/" + operation_id + "/" + value["remote_tool_id"],
            )
        ),
        "source_id": selected.source_binding.payload["source_id"],
        "remote_source_binding_digest": selected.source_binding.digest,
        "remote_client_binding_digest": client.binding.digest,
        "provider_id": provider.provider_id,
        "provider_plugin_id": provider.provider_plugin_id,
        "capability_name": "mcp.tool.invoke",
        "contract_steward_plugin_id": "ai.branespace.core.tools",
        "contract_id": coordinates["invoke_contract_id"],
        "contract_digest": coordinates["invoke_contract_digest"],
        "activated_manifest_digest": client.owner.activated_manifest_digest,
        "runtime_artifact_revision": client.owner.runtime_artifact_revision,
        "effective_policy": combine_agent_tool_policy(
            policy, active_provider_risk=provider.risk_class, contract=None
        ),
        "agent_tool_policy_digest": policy.digest,
        "authentication_class": selected.endpoint_projection.payload["authentication_class"],
        "remote_endpoint_projection_digest": selected.endpoint_projection.digest,
        "endpoint_digest": selected.endpoint_projection.endpoint_digest,
        "observed_catalog_digest": observation.journal.terminal_fact["catalog_digest"],
        **{key: observation.authority.payload.get(key) for key in CONNECTION_COMMITMENT_FIELDS},
    }
    if any(value[name] != item for name, item in expected.items()):
        raise ValueError
