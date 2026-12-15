"""Host-owned, bounded selection snapshots over exact mounted tool contributions."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from itertools import islice
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.tools.preparation.selection import tool_selection_metadata
from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_model_tool_contract_compatibility,
    resolve_typed_tool_projection,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    OAuthResourceAuthorization,
    ready_oauth_typed_authorizations,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteCatalogToolOrigin,
    remote_catalog_binding_choices,
    require_catalog_contents,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

MAX_OPTIONS = 256
MAX_SNAPSHOTS = 16
SNAPSHOT_LIFETIME_SECONDS = 60
SNAPSHOT_SCHEMA_ID = "agent.tool.options_snapshot.v1"


class FunctionToolOptionsUnavailable(RuntimeError):
    """Fixed diagnostics only; provider exceptions and metadata are not diagnostics."""


class FunctionToolConnectionOptionsUnavailable(FunctionToolOptionsUnavailable):
    """Selected connection lists need a fresh review, not a new profile."""


class FunctionToolOptionsConflict(FunctionToolOptionsUnavailable):
    """The caller must refresh and explicitly select from a current snapshot."""


@dataclass(frozen=True, slots=True)
class FunctionToolOption:
    binding_id: str
    source_class: str
    source_id: str
    public_name: str
    public_description: str
    risk_class: str
    effect_class: str
    data_egress_class: str
    provider_id: str
    projection_id: str | None
    remote_tool_id: str | None
    catalog_operation_id: str | None
    connection_id: str | None
    selection_key: str
    review_digest: str
    tool_scope_digest: str
    gateway_renewal_digest: str | None = None


@dataclass(frozen=True, slots=True)
class FunctionToolOptionsResult:
    tool_options_snapshot_id: str
    model_provider_id: str
    model_id: str
    model_contract_id: str
    preset_id: str | None
    preset_revision: str | None
    options: tuple[FunctionToolOption, ...]
    model_scope_digest: str | None = None
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS
    schema_id: str = SNAPSHOT_SCHEMA_ID


@dataclass(frozen=True, slots=True, repr=False)
class _Snapshot:
    result: FunctionToolOptionsResult
    bindings: tuple[SavedToolBinding, ...]
    observation_digest: str
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float
    remote_catalog_operation_ids: tuple[str, ...] = ()


class FunctionToolOptionsCatalog:
    """Select inert bindings only. No provider handler, grant, secret, or leaf scope is released."""

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        monotonic: Callable[[], float] = time.monotonic,
        remote_catalog: RemoteCatalogDiscovery | None = None,
    ) -> None:
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        if remote_catalog is not None and (
            type(remote_catalog) is not RemoteCatalogDiscovery
            or remote_catalog._mounted is not mounted_runtime
            or remote_catalog._authority._home != self._home
            or remote_catalog._authority._roots != self._roots
        ):
            raise FunctionToolOptionsUnavailable("remote_catalog_host_mismatch")
        self._remote_catalog = remote_catalog
        self._clock = monotonic
        self._lock = threading.RLock()
        self._snapshots: dict[str, _Snapshot] = {}
        self._closed = False

    def issue(
        self,
        *,
        model_provider_id: str,
        model_id: str,
        model_contract_id: str,
        preset_id: str | None = None,
        preset_revision: str | None = None,
        remote_catalog_operation_ids: Sequence[str] = (),
        preview_only: bool = False,
    ) -> FunctionToolOptionsResult:
        with self._lock:
            self._require_open()
            self._expire()
            if not preview_only and len(self._snapshots) >= MAX_SNAPSHOTS:
                raise FunctionToolOptionsUnavailable("tool_options_capacity_reached")
            _validate_profile(preset_id, preset_revision)
            selected_catalogs = _catalog_ids(remote_catalog_operation_ids)
            identity = str(uuid.uuid4())
            query = FunctionToolOptionsResult(
                identity,
                model_provider_id,
                model_id,
                model_contract_id,
                preset_id,
                preset_revision,
                (),
            )
            generation, bindings, digest, origins, oauth, model_scope = self._capture(
                query, selected_catalogs
            )
            origins_by_id = {item.binding_id: item for item in origins}
            oauth_by_digest = {
                item.commitments["authorization_binding_digest"]: item for item in oauth
            }
            result = FunctionToolOptionsResult(
                identity,
                model_provider_id,
                model_id,
                model_contract_id,
                preset_id,
                preset_revision,
                tuple(
                    _option(
                        binding,
                        origins_by_id.get(binding.payload["binding_id"]),
                        oauth_by_digest.get(binding.payload["authorization_binding_digest"]),
                    )
                    for binding in bindings
                ),
                model_scope_digest=model_scope,
            )
            if preview_only:
                return result
            self._snapshots[identity] = _Snapshot(
                result,
                bindings,
                digest,
                generation,
                self._clock() + SNAPSHOT_LIFETIME_SECONDS,
                selected_catalogs,
            )
            return result

    def discard(self, snapshot_id: str) -> None:
        with self._lock:
            self._snapshots.pop(snapshot_id, None)

    def resolve(
        self,
        *,
        tool_options_snapshot_id: str,
        binding_ids: Sequence[str],
        model_provider_id: str,
        model_id: str,
        model_contract_id: str,
        preset_id: str | None = None,
        preset_revision: str | None = None,
    ) -> SavedToolBindingSet:
        with self._lock:
            self._require_open()
            self._expire()
            try:
                require_correlation_id(tool_options_snapshot_id)
                _validate_profile(preset_id, preset_revision)
                if (
                    not isinstance(binding_ids, Sequence)
                    or isinstance(binding_ids, str | bytes)
                    or len(binding_ids) > 32
                ):
                    raise ValueError
                selected = tuple(require_correlation_id(item) for item in binding_ids)
                if len(set(selected)) != len(selected):
                    raise ValueError
                snapshot = self._snapshots[tool_options_snapshot_id]
            except KeyError, TypeError, ValueError:
                raise FunctionToolOptionsConflict("tool_options_selection_conflict") from None
            query = snapshot.result
            if (
                query.model_provider_id,
                query.model_id,
                query.model_contract_id,
                query.preset_id,
                query.preset_revision,
            ) != (model_provider_id, model_id, model_contract_id, preset_id, preset_revision):
                raise FunctionToolOptionsConflict("tool_options_selection_conflict")
            by_id = {binding.payload["binding_id"]: binding for binding in snapshot.bindings}
            if any(identity not in by_id for identity in selected):
                raise FunctionToolOptionsConflict("tool_options_selection_conflict")
            try:
                generation, _, digest, _, _, _ = self._capture(
                    query, snapshot.remote_catalog_operation_ids
                )
            except FunctionToolOptionsUnavailable:
                self._snapshots.pop(tool_options_snapshot_id, None)
                raise
            if (
                generation is not snapshot.generation
                or digest != snapshot.observation_digest
                or self._clock() >= snapshot.deadline
            ):
                self._snapshots.pop(tool_options_snapshot_id, None)
                raise FunctionToolOptionsConflict("tool_options_snapshot_stale")
            return SavedToolBindingSet(
                tuple(
                    _with_ordinal(by_id[identity], ordinal)
                    for ordinal, identity in enumerate(selected, start=1)
                )
            )

    def _capture(
        self,
        query: FunctionToolOptionsResult,
        selected_catalogs: tuple[str, ...] = (),
    ) -> tuple[
        PluginRuntimeLoadingResult,
        tuple[SavedToolBinding, ...],
        str,
        tuple[RemoteCatalogToolOrigin, ...],
        tuple[OAuthResourceAuthorization, ...],
        str,
    ]:
        try:
            if selected_catalogs:
                require_catalog_contents(self._remote_catalog, selected_catalogs)
            if type(self._mounted) is not MountedPluginRuntime:
                raise ValueError
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(
                    lambda: self._capture_active(query, selected_catalogs)
                )
        except RemoteCatalogDiscoveryUnavailable:
            raise FunctionToolConnectionOptionsUnavailable(
                "connection_tools_review_required"
            ) from None
        except Exception:
            raise FunctionToolOptionsUnavailable("tool_options_unavailable") from None

    def _capture_active(
        self,
        query: FunctionToolOptionsResult,
        selected_catalogs: tuple[str, ...] = (),
    ) -> tuple[
        PluginRuntimeLoadingResult,
        tuple[SavedToolBinding, ...],
        str,
        tuple[RemoteCatalogToolOrigin, ...],
        tuple[OAuthResourceAuthorization, ...],
        str,
    ]:
        generation = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        if generation is None:
            raise ValueError
        with _borrow_published_runtime_sources(
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            runtime=generation,
        ) as source_inputs:
            return self._capture_with_sources(query, selected_catalogs, generation, source_inputs)

    def _capture_with_sources(self, query, selected_catalogs, generation, source_inputs):
        # A metadata read consumes the published release, not another execution
        # of every plugin's registration. The borrow checks committed lifecycle
        # changes before and after the complete model/tool/connection join.
        storage = runtime_storage_provider(self._home, generation)
        fresh = (
            generation
            if source_inputs is not None
            else load_plugin_runtime_providers(
                home=self._home, plugin_source_roots=self._roots, storage_provider=storage
            )
        )
        current_owner, current_compatibility = resolve_model_tool_contract_compatibility(
            generation,
            provider_id=query.model_provider_id,
            model_id=query.model_id,
            contract_id=query.model_contract_id,
        )
        owner, compatibility = resolve_model_tool_contract_compatibility(
            fresh,
            provider_id=query.model_provider_id,
            model_id=query.model_id,
            contract_id=query.model_contract_id,
        )
        if (
            owner.plugin_id,
            owner.activated_manifest_digest,
            owner.runtime_artifact_revision,
            compatibility.digest,
        ) != (
            current_owner.plugin_id,
            current_owner.activated_manifest_digest,
            current_owner.runtime_artifact_revision,
            current_compatibility.digest,
        ):
            raise ValueError
        option = resolve_model_provider_option(
            home=self._home,
            plugin_source_roots=self._roots,
            runtime_snapshot=fresh,
            storage_provider=storage,
            _source_discovery=None if source_inputs is None else source_inputs[0],
            _activation_candidates=None if source_inputs is None else source_inputs[1],
            provider_id=query.model_provider_id,
            model_id=query.model_id,
        )
        if option.provider_plugin_id != owner.plugin_id or option.capability_name != "model.infer":
            raise ValueError
        model_digest = tool_value_digest(
            "model.provider_options.observation.v1", option.binding_observation()
        )
        discovery = (
            discover_source_plugins(self._roots) if source_inputs is None else source_inputs[0]
        )
        if discovery.errors or discovery.conflicts:
            raise ValueError
        secretless_manifests = {
            record.manifest.id: manifest_contract_digest(record.manifest)
            for record in discovery.records
            if not record.manifest.connection_types
        }
        oauth = ready_oauth_typed_authorizations(
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            maximum=MAX_OPTIONS,
            storage_provider=storage,
        )
        bindings = _typed_bindings(
            fresh,
            query,
            compatibility.digest,
            model_digest,
            secretless_manifests,
            oauth,
            home=self._home,
            roots=self._roots,
            mounted=self._mounted,
            storage_provider=storage,
        )
        mounted_bindings = (
            bindings
            if fresh is generation
            else _typed_bindings(
                generation,
                query,
                compatibility.digest,
                model_digest,
                secretless_manifests,
                oauth,
                home=self._home,
                roots=self._roots,
                mounted=self._mounted,
                storage_provider=storage,
            )
        )
        if (
            bindings != mounted_bindings
            or self._mounted.loading_result_for_host(app_home=self._home, source_roots=self._roots)
            is not generation
        ):
            raise ValueError
        origins = ()
        if selected_catalogs:
            remote = remote_catalog_binding_choices(
                self._remote_catalog,
                operation_ids=selected_catalogs,
                snapshot_id=query.tool_options_snapshot_id,
                model_compatibility_digest=compatibility.digest,
                model_options_observation_digest=model_digest,
                maximum_options=MAX_OPTIONS - len(bindings),
            )
            bindings += remote.bindings
            origins = remote.origins
        observation = bounded_json_value(
            {
                "model_option_digest": model_digest,
                "model_compatibility_digest": compatibility.digest,
                "model_activated_manifest_digest": owner.activated_manifest_digest,
                "model_runtime_artifact_revision": owner.runtime_artifact_revision,
                # Each closed binding has already been independently validated.
                # Commit its digest without multiplying the snapshot node budget
                # by a full schema-bearing record for every unselected option.
                "bindings": [binding.digest for binding in bindings],
                "remote_option_origins": [asdict(origin) for origin in origins],
            },
            maximum_bytes=2_097_152,
        )
        return (
            generation,
            bindings,
            tool_value_digest(SNAPSHOT_SCHEMA_ID, observation),
            origins,
            oauth,
            tool_value_digest(
                "agent.tool.editor_model_scope.v1",
                {
                    "provider_options": model_digest,
                    "compatibility": compatibility.digest,
                    "manifest": owner.activated_manifest_digest,
                    "runtime": owner.runtime_artifact_revision,
                },
            ),
        )

    def _expire(self) -> None:
        now = self._clock()
        for identity in tuple(self._snapshots):
            if self._snapshots[identity].deadline <= now:
                del self._snapshots[identity]

    def _require_open(self) -> None:
        if self._closed:
            raise FunctionToolOptionsUnavailable("tool_options_closed")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._snapshots.clear()


def _catalog_ids(values):
    try:
        if not isinstance(values, Sequence) or isinstance(values, str | bytes) or len(values) > 16:
            raise ValueError
        identities = tuple(require_correlation_id(value) for value in values)
        if len(set(identities)) != len(identities):
            raise ValueError
        return identities
    except Exception:
        raise FunctionToolOptionsConflict("remote_catalog_selection_invalid") from None


def _validate_profile(preset_id: str | None, preset_revision: str | None) -> None:
    if preset_id is None and preset_revision is None:
        return
    validate_preset_id(preset_id)
    validate_preset_revision(preset_revision)


def _typed_bindings(
    runtime: PluginRuntimeLoadingResult,
    query: FunctionToolOptionsResult,
    compatibility_digest: str,
    model_digest: str,
    secretless_manifests: Mapping[str, str],
    oauth_authorizations=(),
    *,
    storage_provider,
    home=None,
    roots=(),
    mounted=None,
) -> tuple[SavedToolBinding, ...]:
    identifiers = sorted(
        islice(
            (
                projection.payload["projection_id"]
                for owner in runtime.function_tool_contributions
                for projection in owner.projections
            ),
            MAX_OPTIONS + 1,
        )
    )
    if len(identifiers) > MAX_OPTIONS or len(set(identifiers)) != len(identifiers):
        raise ValueError
    bindings = []
    for identity in identifiers:
        resolved = resolve_typed_tool_projection(runtime, projection_id=identity)
        if resolved.family.execution_context is not None:
            try:
                services = prepare_tool_services(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    resolved=resolved,
                    storage_provider=storage_provider,
                )
                bindings.append(
                    resolved.saved_execution_binding(
                        binding_id=str(
                            uuid.uuid5(uuid.UUID(query.tool_options_snapshot_id), identity)
                        ),
                        snapshot_id=query.tool_options_snapshot_id,
                        ordinal=1,
                        model_compatibility_digest=compatibility_digest,
                        model_options_observation_digest=model_digest,
                        host_service_bindings=services.bindings,
                    )
                )
            except ValueError:
                continue
            continue
        if resolved.handler.accepts_context:
            if (
                resolved.effective_policy["network_policy_class"] != "none"
                or resolved.effective_policy["effect_floor"] != "read_only"
                or resolved.effective_policy["data_egress_floor"] != "external_provider"
            ):
                continue
            for authorization in oauth_authorizations:
                if (
                    authorization.origin.consumer_binding["provider_id"]
                    != resolved.provider.provider_id
                ):
                    continue
                connection_id = authorization.origin.connection_id
                bindings.append(
                    resolved.saved_oauth_binding(
                        authorization=authorization,
                        binding_id=str(
                            uuid.uuid5(
                                uuid.UUID(query.tool_options_snapshot_id),
                                identity + ":" + connection_id,
                            )
                        ),
                        snapshot_id=query.tool_options_snapshot_id,
                        ordinal=1,
                        model_compatibility_digest=compatibility_digest,
                        model_options_observation_digest=model_digest,
                    )
                )
            continue
        if (
            secretless_manifests.get(resolved.provider.provider_plugin_id)
            != resolved.provider_contribution.activated_manifest_digest
            or resolved.effective_policy["network_policy_class"] != "none"
            or resolved.effective_policy["effect_floor"] != "read_only"
            or resolved.effective_policy["data_egress_floor"] != "none"
        ):
            continue
        bindings.append(
            resolved.saved_secretless_binding(
                binding_id=str(uuid.uuid5(uuid.UUID(query.tool_options_snapshot_id), identity)),
                snapshot_id=query.tool_options_snapshot_id,
                ordinal=1,
                model_compatibility_digest=compatibility_digest,
                model_options_observation_digest=model_digest,
            )
        )
    if len(bindings) > MAX_OPTIONS:
        raise ValueError("tool_options_capacity_reached")
    return tuple(bindings)


def _option(
    binding: SavedToolBinding,
    origin: RemoteCatalogToolOrigin | None,
    oauth: OAuthResourceAuthorization | None = None,
) -> FunctionToolOption:
    value = binding.payload
    policy = value["effective_policy"]
    if (value["source_class"] == "remote_mcp") != (origin is not None):
        raise ValueError("tool_option_origin_unavailable")
    if (
        value["source_class"] == "typed_capability"
        and value["authentication_class"] == "oauth_bearer"
    ) != (oauth is not None):
        raise ValueError("tool_option_origin_unavailable")
    if oauth is not None:
        oauth.require_typed_binding(binding)
    return FunctionToolOption(
        value["binding_id"],
        value["source_class"],
        value["source_id"],
        value["public_name"],
        value["public_description"],
        policy["risk_floor"],
        policy["effect_floor"],
        policy["data_egress_floor"],
        value["provider_id"],
        value["projection_id"],
        value["remote_tool_id"],
        origin.catalog_operation_id if origin is not None else None,
        origin.connection_id
        if origin is not None
        else None
        if oauth is None
        else oauth.origin.connection_id,
        **tool_selection_metadata(value),
    )


def _with_ordinal(binding: SavedToolBinding, ordinal: int) -> SavedToolBinding:
    value = dict(binding.payload)
    definition = AgentToolDefinition.create(
        tool_alias=f"tool_{ordinal:04d}",
        public_name=value["public_name"],
        public_description=value["public_description"],
        arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
            value["arguments_schema_canonical_json"]
        ),
    )
    value.update(ordinal=ordinal, definition_digest=definition.payload["definition_digest"])
    return SavedToolBinding(value)
