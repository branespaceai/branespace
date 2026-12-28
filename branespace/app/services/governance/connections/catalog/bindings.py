"""Scope-free remote Profile candidates from current admitted catalog custody."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from branespace.app.services.agents.tools.preparation.tools import resolve_remote_tool_client
from branespace.app.services.extensions.runtime.loading.dtos import ProviderHandlerReference
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogObservationChanged,
    RemoteCatalogReadinessExpired,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    saved_source_locator,
    selected_definition_groups,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.declarations.policy import combine_agent_tool_policy
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.remote.catalog import MAX_CATALOG_BYTES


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


def require_catalog_contents(catalog, operation_ids):
    """Reject expired transient lists before expensive model/tool preparation.

    Presence is only a negative precheck. The normal binding observation still
    validates current authorization, source, route and canonical journal later.
    """
    if type(catalog) is not RemoteCatalogDiscovery:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_observation_unavailable")
    with catalog._lock:
        catalog._expire()
        if any(identity not in catalog._observations for identity in operation_ids):
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_observation_unavailable")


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
                        # A saved-connection review has fresh option selectors;
                        # the Profile retains the canonical connection choice.
                        "remote_client_options_snapshot_id": observation.requirement.saved_selection.payload[
                            "remote_client_options_snapshot_id"
                        ],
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
    _readiness_revision: int = field(compare=False)
    _catalog: RemoteCatalogDiscovery = field(compare=False)
    _route: _ExactProviderRuntimeRouteSeal = field(compare=False)
    _cutoff_ns: int = field(compare=False)
    _expires_at_epoch_ms: int = field(compare=False)
    _review_destination: str = field(compare=False)
    _source_owner_plugin_id: str | None = field(compare=False)
    _selected_definitions: tuple[tuple[str, str], ...] | None = field(default=None, compare=False)
    _catalog_connection_id: str | None = field(default=None, compare=False)

    @property
    def review_destination(self) -> str:
        """The exact destination sealed by the resolved MCP tool selection."""
        return self._review_destination

    def _require_lifetime_current(self) -> None:
        """Check retained custody/deadlines only; never substitute for authority joins."""
        if self._catalog._closed.is_set() or self._catalog._authority._closed:
            raise RemoteFunctionToolUnavailable("remote_tool_preparation_unavailable")
        if (
            time.monotonic_ns() >= self._cutoff_ns
            or time.time_ns() // 1_000_000 >= self._expires_at_epoch_ms
        ):
            raise RemoteFunctionToolPreparationExpired("remote_tool_preparation_unavailable")

    def require_current(self) -> None:
        self._require_current_with_observations({})

    def _require_current_with_observations(
        self,
        observations,
        *,
        _storage_session=None,
        _transaction_scope=None,
        _require_credentials=False,
    ) -> None:
        """Share exact witness reads within one caller-owned checkpoint only."""
        self._require_source_current(
            observations,
            result_release=False,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            **({"_require_credentials": True} if _require_credentials else {}),
        )

    def _require_admitted_run_current_with_observations(
        self, observations, *, _storage_session=None, _transaction_scope=None
    ) -> None:
        """Recheck frozen lineage; the admitted Run owner enforces its original lease."""
        self._require_source_current(
            observations,
            result_release=False,
            admitted_run=True,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
        )

    def _require_result_release_with_observations(
        self,
        observations,
        *,
        _storage_session=None,
        _transaction_scope=None,
        _prompt_observations=None,
    ) -> None:
        """Recheck a completed result's authority, without renewing invocation."""
        self._require_source_current(
            observations,
            result_release=True,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            **(
                {}
                if _prompt_observations is None
                else {"_prompt_observations": _prompt_observations}
            ),
        )

    def _require_source_current(
        self,
        observations,
        *,
        result_release,
        admitted_run=False,
        _storage_session=None,
        _transaction_scope=None,
        _prompt_observations=None,
        _require_credentials=False,
    ):
        try:
            with self._catalog._mounted.open_operation_scope() as scope:

                def check():
                    from branespace.app.services.agents.tools.authority.binding_observation import (
                        provider_binding_request,
                    )

                    request = provider_binding_request(observations, self)
                    value = self.binding.payload
                    key = (
                        self._catalog,
                        value["observed_catalog_revision"],
                        value["remote_client_options_snapshot_id"],
                        self._readiness_revision,
                        self._selected_definitions,
                        result_release,
                        admitted_run,
                    )
                    if request is not None:
                        key = (*key, "provider")
                    elif _require_credentials:
                        key = (*key, "active_credential")
                    if key not in observations:
                        from branespace.app.services.agents.tools.authority.binding_observation import (
                            borrowed_prompt_observations,
                            borrowed_source_inputs,
                        )

                        sources = borrowed_source_inputs(observations, self._catalog)
                        observations[key] = self._binding_observation(
                            maintenance=request is None and not _require_credentials,
                            result_release=result_release,
                            admitted_run=admitted_run,
                            _storage_session=_storage_session,
                            _transaction_scope=_transaction_scope,
                            **({} if sources is None else {"_source_inputs": sources}),
                            _prompt_observations=(
                                _prompt_observations
                                if _prompt_observations is not None
                                else borrowed_prompt_observations(observations)
                            ),
                        )
                    self._require_binding_observation_current(
                        observations[key], result_release=result_release, admitted_run=admitted_run
                    )
                    self._require_route_current()
                    if request is not None:
                        request.capture(observations[key], observations.transfer)

                scope._run_while_active(check)
        except Exception:
            raise RemoteFunctionToolUnavailable("remote_tool_preparation_unavailable") from None

    def _binding_observation(
        self,
        *,
        maintenance=False,
        result_release=False,
        admitted_run=False,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _prompt_observations=None,
        _with_authorization=False,
    ):
        if _with_authorization and (not admitted_run or result_release or _storage_session is None):
            raise ValueError("A tool resource must be acquired in its admitted Run read.")
        value = self.binding.payload
        arguments = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
        locator = saved_source_locator(self._catalog, value)
        if result_release:
            item = self._catalog._saved_result_source_observation_at(
                *arguments,
                readiness_revision=self._readiness_revision,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                **({} if _source_inputs is None else {"_source_inputs": _source_inputs}),
                **locator,
                _prompt_observations=_prompt_observations,
                _selected_definitions=self._selected_definitions,
            )
        elif admitted_run:
            item = self._catalog._saved_run_source_observation_at(
                *arguments,
                maintenance=maintenance,
                readiness_revision=self._readiness_revision,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                **({} if _source_inputs is None else {"_source_inputs": _source_inputs}),
                **locator,
                _prompt_observations=_prompt_observations,
                _selected_definitions=self._selected_definitions,
                **({"_with_authorization": True} if _with_authorization else {}),
            )
        else:
            item = self._catalog._saved_binding_observation_at(
                *arguments,
                maintenance=maintenance,
                readiness_revision=self._readiness_revision,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                **({} if _source_inputs is None else {"_source_inputs": _source_inputs}),
                **locator,
                _prompt_observations=_prompt_observations,
                _selected_definitions=self._selected_definitions,
            )
        if _with_authorization:
            item, authorization = item
        self._require_binding_observation_current(
            item, result_release=result_release, admitted_run=admitted_run
        )
        return (item, authorization) if _with_authorization else item

    def _require_binding_observation_current(
        self, item, *, result_release=False, admitted_run=False
    ) -> None:
        """Check each retained tool even when its exact witness is shared locally."""
        if result_release or admitted_run:
            if self._catalog._closed.is_set() or self._catalog._authority._closed:
                raise ValueError
        else:
            try:
                self._require_lifetime_current()
            except RemoteFunctionToolPreparationExpired:
                raise
            except RemoteFunctionToolUnavailable:
                raise ValueError from None
        if (
            item.journal.record.payload["operation_id"] != self._operation_id
            or item.readiness_revision != self._readiness_revision
            or item.generation is not self._route._runtime_snapshot
            or item.selection.source_binding.payload["owner_plugin_id"]
            != self._source_owner_plugin_id
            or type(self._review_destination) is not str
            or self._review_destination != item.selection.endpoint_projection.payload["endpoint"]
        ):
            raise ValueError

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


class RemoteFunctionToolCatalogChanged(RemoteFunctionToolUnavailable):
    """A saved tool's catalog lineage requires explicit Profile review."""


class RemoteFunctionToolPreparationExpired(RemoteFunctionToolUnavailable):
    """Saved readiness or retained preparation crossed its original fixed deadline."""


def prepare_remote_function_tools(
    *,
    catalog: RemoteCatalogDiscovery | None,
    bindings: SavedToolBindingSet,
    home,
    roots,
    mounted,
    _retained: tuple[PreparedRemoteFunctionTool, ...] | None = None,
    _storage_session=None,
) -> tuple[PreparedRemoteFunctionTool, ...]:
    """Validate selections in catalog groups; retain existing witness/cutoff on recheck."""
    try:
        return _prepare_remote_tools(
            catalog, bindings, home, roots, mounted, _retained, _storage_session
        )
    except RemoteCatalogObservationChanged:
        raise RemoteFunctionToolCatalogChanged("profile_tools_changed") from None
    except RemoteCatalogReadinessExpired, RemoteFunctionToolPreparationExpired:
        raise RemoteFunctionToolPreparationExpired("remote_tool_preparation_unavailable") from None
    except Exception:
        raise RemoteFunctionToolUnavailable("remote_tool_preparation_unavailable") from None


def _prepare_remote_tools(catalog, bindings, home, roots, mounted, retained, storage_session=None):
    if type(bindings) is not SavedToolBindingSet:
        raise ValueError
    selected = tuple(
        item for item in bindings.bindings if item.payload["source_class"] == "remote_mcp"
    )
    if retained is not None and (type(retained) is not tuple or len(retained) != len(selected)):
        raise ValueError
    if not selected:
        return ()
    if (
        type(catalog) is not RemoteCatalogDiscovery
        or catalog._authority._home != home
        or catalog._authority._roots != roots
        or catalog._mounted is not mounted
    ):
        raise ValueError
    observations, prepared, selections = {}, [], selected_definition_groups(selected)
    for index, binding in enumerate(selected):
        value = binding.payload
        revision = value["observed_catalog_revision"]
        previous = None if retained is None else retained[index]
        if previous is not None:
            if (
                type(previous) is not PreparedRemoteFunctionTool
                or previous.binding != binding
                or previous._catalog is not catalog
            ):
                raise ValueError
            previous._require_lifetime_current()
            previous._require_route_current()
        key = (
            revision,
            value["remote_client_options_snapshot_id"],
            None if previous is None else previous._readiness_revision,
        )
        if key not in observations:
            observations[key] = catalog._saved_binding_observation_at(
                revision,
                key[1],
                maintenance=True,
                readiness_revision=key[2],
                _storage_session=storage_session,
                **saved_source_locator(catalog, value),
                _selected_definitions=selections[(revision, key[1])],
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
                observation.readiness_revision,
                catalog,
                route,
                observation.cutoff_ns
                if previous is None
                else min(observation.cutoff_ns, previous._cutoff_ns),
                observation.expires_at_epoch_ms
                if previous is None
                else min(observation.expires_at_epoch_ms, previous._expires_at_epoch_ms),
                observation.selection.endpoint_projection.payload["endpoint"],
                observation.selection.source_binding.payload["owner_plugin_id"],
                selections[(revision, key[1])],
                observation.selection.connection_id,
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


_TRANSFER_IMPLEMENTATIONS = tuple(
    (name, getattr(PreparedRemoteFunctionTool, name))
    for name in (
        "_require_admitted_run_current_with_observations",
        "_require_source_current",
        "_binding_observation",
        "_require_binding_observation_current",
        "_require_route_current",
    )
)


_PUBLIC_CONTEXT_METHODS = (
    *_TRANSFER_IMPLEMENTATIONS,
    (
        "_require_result_release_with_observations",
        PreparedRemoteFunctionTool._require_result_release_with_observations,
    ),
)


def _public_context_original(live, selected, sources):
    from branespace.app.services.agents.runs.function_tools.execution import (
        currentness,
        persistence,
        selected_currentness,
    )
    from branespace.app.services.agents.runs.sequential.execution.currentness import computer
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
        original_profile_configuration,
    )
    from branespace.app.services.agents.tools.preparation import services

    from .saved_observations import public_materializers_original

    if not _original_dispatch(
        live,
        currentness.FunctionToolRunCurrentness,
        (*currentness._REVALIDATION_IMPLEMENTATIONS, *currentness._INVOCATION_IMPLEMENTATIONS),
    ) or not _original_dispatch(
        selected,
        selected_currentness.SelectedFunctionToolCurrentness,
        selected_currentness._PUBLIC_CONTEXT_DISPATCH,
    ):
        return False
    if (
        not _original_dispatch(
            selected.storage, persistence.RunStorage, persistence._PUBLIC_CURRENTNESS_DISPATCH
        )
        or not selected.storage.public_catalog_composition_supported()
        or not public_materializers_original()
        or selected._remote_context is not None
        or live._memory is not None
        or not _original_dispatch(
            live._computer,
            computer.SequentialComputerCurrentnessProof,
            computer._CURRENTNESS_INSPECTION_IMPLEMENTATIONS,
        )
        or not original_profile_configuration(live._profile)
        or (
            selected_currentness._require_typed_authorizations,
            services.require_profile_tool_services,
        )
        != selected_currentness._PUBLIC_CONTEXT_AUTHORIZATION
    ):
        return False
    profile = live._profile
    if type(profile.remote_tools) is not tuple or any(
        not _original_dispatch(item, PreparedRemoteFunctionTool, _PUBLIC_CONTEXT_METHODS)
        for item in profile.remote_tools
    ):
        return False
    bindings = tuple(
        item
        for item in profile.record.document.function_tool_bindings.bindings
        if item.digest in sources
    )
    tools = tuple(item for item in profile.remote_tools if item.binding.digest in sources)
    return (
        bool(sources)
        and len(bindings) == len(tools) == len(sources)
        and all(
            item.payload["source_class"] == "remote_mcp"
            and item.payload["authentication_class"] == "none"
            and item.payload["schema_version"] == 1
            for item in bindings
        )
    )


def prepare_public_context_sources(live, selected, sources):
    """An inert optional plan for this call only; no storage or authority result."""
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _mounted_publication_state,
    )
    from branespace.kernel.ports.tools.currentness import PublicCatalogSelector

    from .saved_observations import _capture_public_saved

    if not _public_context_original(live, selected, sources):
        return None
    profile, entries = live._profile, []
    generation = profile.agent.generation
    if generation._publication_metadata is None:
        return None
    state = _mounted_publication_state(profile.home, profile.mounted_runtime, generation)
    with state.lock:
        state._require_namespace_inputs()
        if not state.namespace_ready or state.namespace_changed:
            return None
        inputs = state.source_inputs
    for tool in profile.remote_tools:
        if tool.binding.digest not in sources:
            continue
        catalog, value = tool._catalog, tool.binding.payload
        captured = _capture_public_saved(
            catalog, generation, value["source_id"], tool._readiness_revision
        )
        if captured is NotImplemented:
            return None
        if (
            tool._route._runtime_snapshot is not generation
            or catalog._mounted is not profile.mounted_runtime
            or catalog._provider is not selected.storage.provider
        ):
            return None
        selector = PublicCatalogSelector(
            value["source_id"],
            value["observed_catalog_revision"],
            tool._readiness_revision,
            value["remote_client_options_snapshot_id"],
            tool._selected_definitions,
        )
        entries.append((tool, captured, selector))
    return _PublicContextSources(
        live,
        selected,
        sources,
        tuple(entries),
        inputs,
        time.time_ns() // 1_000_000,
        time.monotonic_ns(),
    )


@dataclass(frozen=True, slots=True)
class _PublicContextSources:
    live: object
    selected: object
    sources: frozenset
    entries: tuple
    inputs: tuple
    anchor_ms: int
    anchor_ns: int

    @property
    def selectors(self):
        return tuple(dict.fromkeys(item[2] for item in self.entries))

    def apply(self, facts, runtime):
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _MountedRuntimeNamespaceChanged,
        )

        from .saved_observations import _capture_public_saved

        if not _public_context_original(self.live, self.selected, self.sources):
            return NotImplemented
        profile = self.live._profile
        tools = tuple(item for item in profile.remote_tools if item.binding.digest in self.sources)
        if any(tool is not entry[0] for tool, entry in zip(tools, self.entries, strict=True)):
            return NotImplemented
        for tool, captured, selector in self.entries:
            current = _capture_public_saved(
                tool._catalog,
                profile.agent.generation,
                selector.source_id,
                selector.readiness_revision,
            )
            if (
                current is NotImplemented
                or current[0] is not captured[0]
                or current[1] is not captured[1]
                or current[2] != captured[2]
            ):
                return NotImplemented
        try:
            with runtime.namespace_observation(facts.runtime_changes) as namespace:
                namespace.consume(
                    home=profile.home,
                    roots=profile.source_roots,
                    mounted=profile.mounted_runtime,
                    selected=(),
                    strict=True,
                )
        except _MountedRuntimeNamespaceChanged:
            return NotImplemented
        with runtime.namespace_observation(facts.runtime_changes) as namespace:
            self.selected._require_participant_callbacks(
                self.live,
                facts.delegation,
                self.sources,
                runtime_observation=namespace,
                resolve_computer=False,
                public_catalogs=(self, facts, runtime),
            )
        return True

    def observations(self, facts, runtime):
        from .saved_observations import _materialize_public_saved

        values = dict(zip(self.selectors, facts.public_catalogs, strict=True))
        result = {}
        for tool, captured, selector in self.entries:
            key = (
                tool._catalog,
                selector.revision,
                selector.snapshot_id,
                selector.readiness_revision,
                selector.selected_definitions,
                True,
                False,
            )
            if key not in result:
                with runtime.namespace_observation(facts.runtime_changes) as namespace:
                    item, _ = _materialize_public_saved(
                        tool._catalog,
                        selector.snapshot_id,
                        generation=self.live._profile.agent.generation,
                        facts=values[selector],
                        captured=captured,
                        source_inputs=self.inputs,
                        namespace=namespace,
                        maintenance=True,
                        anchor_ms=self.anchor_ms,
                        anchor_ns=self.anchor_ns,
                    )
                result[key] = item
        return result
