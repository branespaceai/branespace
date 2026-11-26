"""Selected text planning metadata and complete fresh embedding-claim inputs.

Only the original host planner participates. The retained model route contains
metadata, not permission; the exact claim writer re-runs all parent policy.
"""

from contextlib import contextmanager
from inspect import getattr_static
from types import FunctionType, MethodType

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
)
from branespace.app.services.models.embedding import bindings, multimodal_binding
from branespace.app.services.models.embedding.binding_evidence import (
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.models.embedding.bound_operation import (
    _EmbeddingPreparationRequired,
    _sealed_parent_operation_inputs,
)
from branespace.app.services.models.embedding.currentness import (
    _ProfileScopedModelEmbeddingBindingCurrentness,
    _require_preparation_owner,
)
from branespace.app.services.models.provider_options import queries as options_queries

from ..maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
)
from ..sources.canonical import is_message_source

_RESOLVE_PROJECTION = multimodal_binding.resolve_projection_embedding_binding
_RESOLVE_OPTION = options_queries.resolve_model_provider_option
_CAPTURE_ROUTE = bindings._resolve_profile_scoped_model_embedding_route_currentness
_REVALIDATE_ROUTE = bindings._revalidate_profile_scoped_model_embedding_route_currentness


class _ClaimStorage:
    """Expose the exact selected writer only while its parent phase is active."""

    def __init__(self):
        self._storage = None

    @contextmanager
    def bind(self, storage):
        if self._storage is not None:
            raise ValueError("Embedding claim is already bound.")
        self._storage = storage
        try:
            yield
        finally:
            self._storage = None

    def selected(self, session, scope):
        storage = self._storage
        if storage is None or storage.source.session is not session or storage.scope is not scope:
            raise ValueError("Embedding claim changed its exact planning owner.")
        return storage


class _ResolutionCapture:
    def __init__(self, resolver, facts, target):
        self.home, self.roots = resolver._app_home, resolver._plugin_source_roots
        self.mounted, self.runtime = resolver._mounted_runtime, facts.runtime_snapshot
        self.caller, self.target = facts.activated_provider.plugin_id, target
        self.route, self.completed = None, False

    def before_read(self, session):
        if self.route is not None:
            raise ValueError("Embedding route was captured twice.")
        self.route = _CAPTURE_ROUTE(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            caller_plugin_id=self.caller,
            provider_id=self.target.provider_id,
            model_id=self.target.model_id,
            mounted_runtime=self.mounted,
            storage_session=session,
        )
        self.route._metadata_observation.require_current(session, self.route)

    def after_read(self, session):
        if self.route is None or self.completed:
            raise ValueError("Embedding route capture is unavailable.")
        _REVALIDATE_ROUTE(
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            route=self.route,
            storage_session=session,
        )
        self.route._metadata_observation.require_current(session, self.route)
        self.completed = True

    def finish(self, resolution):
        # The options owner has acknowledged both read cleanups. Join the exact
        # original route to its validated return value; never reconstruct pins.
        binding = resolution.binding
        if not self.completed or type(binding) is not ModelEmbeddingOperationBindingContext:
            return None
        bindings._require_profile_scoped_model_embedding_binding_matches_route(
            binding=binding,
            route=self.route,
        )
        _require_preparation_owner(self.route, self.runtime, self.roots)
        return _ProfileScopedModelEmbeddingBindingCurrentness(binding, self.route, binding.digest)


def resolution_capture(resolver, facts, target):
    """Choose the optional original local-text capture before any new SQL."""
    if (
        not _OWNER_TYPES
        or not _original_owner(resolver, _OWNER_TYPES[1])
        or not _original_owner(resolver._mounted_runtime, MountedPluginRuntime)
        or facts.runtime_snapshot._publication_metadata is None
        or multimodal_binding.resolve_projection_embedding_binding is not _RESOLVE_PROJECTION
        or multimodal_binding.resolve_model_provider_option is not _RESOLVE_OPTION
        or bindings._resolve_profile_scoped_model_embedding_route_currentness is not _CAPTURE_ROUTE
        or bindings._revalidate_profile_scoped_model_embedding_route_currentness
        is not _REVALIDATE_ROUTE
    ):
        return None
    # This is inert eligibility, not a substitute route. Multimodal, connection
    # and custom resolution preserve their ordinary preparation unchanged.
    try:
        static = bindings._resolve_model_embedding_static_evidence(
            plugin_source_roots=resolver._plugin_source_roots,
            runtime_snapshot=facts.runtime_snapshot,
            caller_plugin_id=facts.activated_provider.plugin_id,
            provider_id=target.provider_id,
            profile_scoped=True,
            _source_records=facts.runtime_snapshot._published_source_discovery.records,
        )
    except AttributeError, ModelEmbeddingBindingError:
        return None
    if static.authority_snapshot.connection_type_id is not None:
        return None
    return _ResolutionCapture(resolver, facts, target)


def claim_inputs(
    *,
    invoker,
    record,
    prepared,
    current_request,
    child,
    parent,
    selected_storage,
    require_current_facts,
):
    """Capture exact inert selectors; a later writer owns every live input."""
    from ..persistence.projections import uses_original_projection_operation
    from .planner_facts import owned_planning_request

    owners = _claim_owners(invoker)
    if owners is None or current_request.material is None:
        return None
    planner, resolver, retained, mounted = owners
    request = owned_planning_request(planner, record, prepared, current_request)
    if request is None or not uses_original_projection_operation(invoker._storage):
        return None
    attempt = retained._active_attempt()
    binding = None if attempt is None else attempt.binding
    seal = None if binding is None else binding.embedding_currentness
    if (
        type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
        or binding.resolution.binding is not seal.binding
        or seal.binding != child.binding
        or seal._route._publication is None
    ):
        return None

    def inspect_claim(session, scope):
        current = _claim_owners(invoker)
        if current is None or any(
            left is not right for left, right in zip(current, owners, strict=True)
        ):
            raise _EmbeddingPreparationRequired
        storage = selected_storage(session, scope)
        _require_claim_plan(
            planner,
            resolver,
            record,
            prepared,
            request,
            storage,
            require_current_facts,
        )

    return _sealed_parent_operation_inputs(
        home=invoker._app_home,
        roots=invoker._plugin_source_roots,
        child=child,
        runtime=binding.facts.runtime_snapshot,
        binding_seal=seal,
        parent=parent,
        mounted=invoker._mounted_runtime,
        inspect_claim=inspect_claim,
    )


def _require_claim_plan(
    planner, resolver, record, prepared, request, storage, require_current_facts
):
    """The original scalar policy order, with every fact in this admitted writer."""
    from ..maintenance.authorization import observe_maintenance_authorization
    from ..maintenance.contracts import (
        RelevanceHostProjectionRouteDrifted,
        record_matches_prepared,
        same_prepared_execution,
    )
    from .planner_facts import planner_configuration, prepare_provider_plan_request, provider_plan

    with planner_configuration(
        resolver,
        current_request=request.operation,
        planning_request=request,
        selected_storage=storage,
    ) as configuration:
        if storage._planning_fixed is None:
            raise _EmbeddingPreparationRequired
        authorization = planner._prepare_record_authorization(
            record,
            source_plugin_id=prepared.source.source_plugin_id,
            embedding_preplan=prepared.embedding_preplan,
            observation=configuration,
        )
        if authorization is None:
            raise _EmbeddingPreparationRequired
        require_current_facts(storage, authorization)
        planned = prepare_provider_plan_request(
            resolver,
            source=authorization.source,
            activated_records=authorization.activated_records,
            sealed_route=authorization.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
            embedding_preplan=authorization.embedding_preplan,
            require_maintenance_authorization=lambda selected: observe_maintenance_authorization(
                authority_scope=authorization.maintenance_authority_scope,
                storage=selected,
            ),
            configuration=configuration,
        )
        if planned is None:
            raise _EmbeddingPreparationRequired
        selected, ranking_request, _ = planned
        descriptor = resolver._embedding_bindings.retained_ranking(
            resolver=resolver,
            facts=selected.facts,
            request=ranking_request,
        )
        if descriptor is None:
            # A new count/recipe needs the original pure provider callback.
            # No started event exists; the untouched writer must retire first.
            raise _EmbeddingPreparationRequired
        current = planner._prepare_from_provider_plan(
            authorization,
            provider_plan(selected, authorization.embedding_preplan, descriptor),
        )
        if not record_matches_prepared(record, current) or not same_prepared_execution(
            prepared, current
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "Relevance projection execution facts drifted."
            )


def _original_owner(owner, expected):
    if (
        type(owner) is not expected
        or expected.__getattribute__ is not object.__getattribute__
        or getattr_static(expected, "__getattr__", None) is not None
    ):
        return False
    try:
        instance = object.__getattribute__(owner, "__dict__")
    except AttributeError:
        instance = {}
    return all(
        name not in instance and getattr_static(owner, name, None) is value
        for name, value in _OWNER_PROGRAMS[expected]
    )


def _claim_owners(invoker):
    if not _OWNER_TYPES:
        return None
    planner_type, resolver_type, retained_type, invoker_type = _OWNER_TYPES
    if not _original_owner(invoker, invoker_type):
        return None
    planner = getattr_static(invoker, "_planner", None)
    if not _original_owner(planner, planner_type):
        return None
    method = getattr_static(planner, "_revalidate_provider_plan", None)
    if type(method) is not MethodType:
        return None
    resolver = method.__self__
    if not _original_owner(resolver, resolver_type):
        return None
    retained = getattr_static(resolver, "_embedding_bindings", None)
    mounted = getattr_static(resolver, "_mounted_runtime", None)
    if (
        not _original_owner(retained, retained_type)
        or not _original_owner(mounted, MountedPluginRuntime)
        or getattr_static(invoker, "_mounted_runtime", None) is not mounted
    ):
        return None
    registry = getattr_static(mounted, "_operation_scope_registry", None)
    if not _original_owner(registry, PluginRuntimeOperationScopeRegistry):
        return None
    if (
        PluginRuntimeOperationScope.__getattribute__ is not object.__getattribute__
        or getattr_static(PluginRuntimeOperationScope, "__getattr__", None) is not None
        or any(
            getattr_static(PluginRuntimeOperationScope, name, None) is not method
            for name, method in _OWNER_PROGRAMS[PluginRuntimeOperationScope]
        )
    ):
        return None
    return planner, resolver, retained, mounted


def initialize_programs():
    from ..maintenance.planning import RelevanceHostProjectionPlanner
    from ..maintenance.worker_protocol import RelevanceHostProjectionWorkerInvoker
    from .embedding_plans import ProjectionEmbeddingPlanBindings
    from .production import _ProductionRelevanceResolver

    global _OWNER_TYPES, _OWNER_PROGRAMS
    if _OWNER_TYPES:
        raise ValueError("Projection handoff programs were already captured.")
    _OWNER_TYPES = (
        RelevanceHostProjectionPlanner,
        _ProductionRelevanceResolver,
        ProjectionEmbeddingPlanBindings,
        RelevanceHostProjectionWorkerInvoker,
    )
    _OWNER_PROGRAMS = {
        cls: tuple(
            (name, value)
            for name, value in vars(cls).items()
            if isinstance(value, (FunctionType, staticmethod, classmethod, property))
        )
        for cls in (
            *_OWNER_TYPES,
            MountedPluginRuntime,
            PluginRuntimeOperationScopeRegistry,
            PluginRuntimeOperationScope,
        )
    }


# Installed by the completed production module, before any request. These are
# implementation identities only, never retained session facts or authority.
_OWNER_TYPES, _OWNER_PROGRAMS = (), {}


def require_operation_current_facts(
    self,
    storage,
    authorization,
    *,
    record,
    prepared,
    operation,
    require_exact_target,
    require_material_authority=None,
):
    if authorization.maintenance_authority_scope != prepared.maintenance_authority_scope:
        raise RelevanceHostProjectionRouteDrifted("relevance maintenance scope changed")
    self._require_operation_authority_current(
        record=record, prepared=prepared, operation=operation, selected=storage
    )
    current_revision = authorization.source_coordinate.corpus_revision
    target_revision = operation.target_corpus_revision
    # Immutable appended messages may be coalesced after the exact
    # sealed operation. Eligibility changes and change-back still fail.
    growth = (
        require_exact_target
        and current_revision > target_revision
        and is_message_source(authorization.source)
        and storage.source.messages.growth_preserves_messages(
            after_revision=target_revision, minimum_revision=current_revision
        )
    )
    if current_revision < target_revision or (
        require_exact_target and current_revision != target_revision and not growth
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance source target is no longer exact"
        )
    if require_material_authority is not None:
        require_material_authority(storage)
