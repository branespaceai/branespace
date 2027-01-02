"""Coherent selected Core facts for pure relevance and embedding planning."""

from contextlib import contextmanager, nullcontext
from threading import get_ident

from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.kernel.domain.domain_records.projections import DomainRecordCorpusAdvanced
from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSchemaArtifact
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

from ..maintenance.authorization import (
    MaintenanceAuthorizationRead,
    confirm_maintenance_authorization,
)
from ..maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPlanningObservation,
    RelevanceHostProjectionProviderPlan,
    RelevanceHostProjectionSourceAdvanced,
)
from ..maintenance.planner_protocol import RelevanceHostProjectionPlannerPhase


@contextmanager
def planner_configuration(
    resolver, *, current_request=None, planning_request=None, selected_storage=None
):
    """Share exact dependencies only inside one live, coherent host observation."""
    boundary = (
        nullcontext(selected_storage)
        if selected_storage is not None
        else resolver._storage.read()
        if current_request is None
        else resolver._storage.read_operation(current_request)
    )
    with boundary as storage:
        session, thread, active = storage.source.session, get_ident(), True
        lifecycle, statuses, settings = {}, {}, {}
        if planning_request is not None:
            from branespace.kernel.services.extensions.plugins.activation import (
                activation_statuses_from_events,
            )

            fixed = storage.acquire_planning_fixed(planning_request)
            if fixed is not NotImplemented:
                lifecycle.update(dict.fromkeys(fixed.request.activation_plugin_ids))
                lifecycle.update(
                    (value.lifecycle.plugin_id, value.lifecycle) for value in fixed.activations
                )
                statuses.update(
                    activation_statuses_from_events(
                        value.activation_event
                        for value in fixed.activations
                        if value.activation_event is not None
                    )
                )
                settings.update(fixed.authority.settings)

        def require_live():
            if not active or get_ident() != thread or storage.source.session is not session:
                raise ValueError("Planner configuration observation is no longer active.")
            session.require_coherent_read()

        def read_configuration(plugin_ids):
            require_live()
            wanted = tuple(sorted(set(plugin_ids)))
            missing = tuple(plugin_id for plugin_id in wanted if plugin_id not in lifecycle)
            if missing:
                records, current = configuration_facts_for_session(session, plugin_ids=missing)
                for plugin_id in missing:
                    lifecycle[plugin_id] = None
                for record in records:
                    if record.plugin_id not in missing:
                        raise ValueError(
                            "Planner activation observation returned a foreign plugin."
                        )
                    lifecycle[record.plugin_id] = record
                statuses.update(current)
            return (
                tuple(
                    lifecycle[plugin_id] for plugin_id in wanted if lifecycle[plugin_id] is not None
                ),
                {plugin_id: statuses[plugin_id] for plugin_id in wanted if plugin_id in statuses},
            )

        def read_settings(plugin_id):
            require_live()
            if plugin_id not in settings:
                value = session.settings.get(plugin_id=plugin_id)
                if len(settings) >= 64:
                    settings.pop(next(iter(settings)))
                settings[plugin_id] = value
            return settings[plugin_id]

        try:
            yield RelevanceHostProjectionPlanningObservation(
                storage, read_configuration, read_settings
            )
        finally:
            active = False
            storage._planning_fixed = None


def prepare_provider_plan_request(
    resolver,
    *,
    source,
    activated_records,
    sealed_route,
    source_coordinate,
    generation,
    embedding_preplan,
    require_maintenance_authorization,
    configuration=None,
):
    """Read completion dependencies once, with model callbacks outside the observation."""
    coordinates = dict(
        sealed_route=sealed_route, source_coordinate=source_coordinate, generation=generation
    )

    def request_for(selected, storage):
        authorization_read = require_maintenance_authorization(storage)
        if (
            type(authorization_read) is not MaintenanceAuthorizationRead
            or authorization_read.storage is not storage
        ):
            authorization_read = None
        count = resolver._source_item_upper_bound(
            source=source,
            activated_records=activated_records,
            source_coordinate=source_coordinate,
            storage=storage,
        )
        request = resolver._ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            **coordinates,
            selected=selected,
            source_item_upper_bound=count,
            storage=storage,
        )
        return selected, request, authorization_read

    if configuration is not None:
        selected = resolver._revalidate_embedding_preplan(
            **coordinates, embedding_preplan=embedding_preplan, configuration=configuration
        )
        return None if selected is None else request_for(selected, configuration.storage)
    if (
        resolver._embedding_bindings.has_retained_binding()
        and embedding_preplan.compatible_promoted_generation is None
    ):
        with planner_configuration(resolver) as configuration:
            selected = resolver._revalidate_embedding_preplan(
                **coordinates, embedding_preplan=embedding_preplan, configuration=configuration
            )
            if selected is not None:
                return request_for(selected, configuration.storage)
    # Cold model discovery and release-compatibility checks may invoke provider
    # code. Finish those before opening the source-count observation.
    selected = resolver._revalidate_embedding_preplan(
        **coordinates, embedding_preplan=embedding_preplan
    )
    with resolver._storage.read() as storage:
        return request_for(selected, storage)


def provider_plan(selected, embedding_preplan, descriptor):
    return RelevanceHostProjectionProviderPlan(
        activated_provider=selected.facts.activated_provider,
        ranking_descriptor=descriptor,
        embedding_target_digest=selected.target.digest,
        embedding_binding_digest=selected.binding.digest,
        document_embedding_child=embedding_preplan.document_embedding_child,
        compatible_promoted_generation=selected.compatible_promoted_generation,
        promoted_source_compatibility=selected.promoted_source_compatibility,
    )


def revalidate_retained_provider_plan(
    resolver,
    *,
    read_authorization,
    require_maintenance_authorization,
    current_request=None,
    consume_retained=None,
    planning_request=None,
):
    """Share current host inputs without running any provider in their snapshot."""
    if not resolver._embedding_bindings.has_retained_binding(include_prepared=True):
        return None
    try:
        descriptor = None
        with planner_configuration(
            resolver,
            current_request=current_request,
            planning_request=planning_request,
        ) as configuration:
            authorization = read_authorization(configuration)
            if authorization is None:
                return None
            prepared = prepare_provider_plan_request(
                resolver,
                source=authorization.source,
                activated_records=authorization.activated_records,
                sealed_route=authorization.sealed_route,
                source_coordinate=authorization.source_coordinate,
                generation=authorization.generation,
                embedding_preplan=authorization.embedding_preplan,
                require_maintenance_authorization=lambda storage: require_maintenance_authorization(
                    authorization.maintenance_authority_scope, storage=storage
                ),
                configuration=configuration,
            )
            if prepared is None:
                return None
            selected, request, authorization_read = prepared
            if consume_retained is not None:
                descriptor = resolver._embedding_bindings.retained_ranking(
                    resolver=resolver, facts=selected.facts, request=request
                )
                if descriptor is not None:
                    consume_retained(
                        configuration.storage,
                        authorization,
                        provider_plan(selected, authorization.embedding_preplan, descriptor),
                    )
        confirm_maintenance_authorization(
            authorization_read,
            lambda: require_maintenance_authorization(
                authorization.maintenance_authority_scope, storage=None
            ),
        )
        if descriptor is None:
            descriptor = resolver._embedding_bindings.describe_ranking(
                resolver=resolver, facts=selected.facts, request=request
            )
        return authorization, provider_plan(selected, authorization.embedding_preplan, descriptor)
    except RelevanceHostProjectionMaintenanceUnavailable:
        raise
    except DomainRecordCorpusAdvanced as error:
        raise RelevanceHostProjectionSourceAdvanced(
            "source corpus advanced during planning"
        ) from error
    except Exception:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "production relevance provider plan is unavailable"
        ) from None


def read_planner_configuration(resolver, sealed_route, runtime_snapshot, *, configuration=None):
    # Source edits advertise a future release, not a change to the exact
    # executable/schema publication already mounted in this Core process.
    publication = runtime_snapshot._publication_metadata
    if publication is None:
        raise ValueError("relevance planner publication unavailable")
    candidates = publication.materialize_activation_candidates(
        plugin_ids=(sealed_route.provider.provider_plugin_id,),
    )
    with (
        planner_configuration(resolver) if configuration is None else nullcontext(configuration)
    ) as configuration:
        records, statuses = configuration.read_configuration(
            (sealed_route.provider.provider_plugin_id,)
        )
        provider = sealed_route.provider
        matches = tuple(
            activated
            for activated in currently_activated_plugin_manifests(
                lifecycle_records=records,
                activation_candidates=candidates,
                activation_statuses=statuses,
            )
            if activated.plugin_id == provider.provider_plugin_id
            and activated.version == provider.provider_plugin_version
            and activated.manifest_digest == provider.provider_manifest_digest
            and activated.runtime_artifact_revision == provider.provider_runtime_artifact_revision
        )
        if len(matches) != 1:
            raise ValueError("relevance planner activation unavailable")
        activated = matches[0]
        identities = tuple(
            identity
            for identity in runtime_snapshot.activated_manifest_digests
            if identity.plugin_id == activated.plugin_id
            and identity.manifest_digest == activated.manifest_digest
            and identity.runtime_artifact_revision == activated.runtime_artifact_revision
        )
        if len(identities) != 1:
            raise ValueError("relevance planner runtime unavailable")
        if not activated.manifest.settings_schema:
            raise ValueError("relevance planner settings schema unavailable")
        artifact = PluginSettingsSchemaArtifact(
            plugin_id=activated.plugin_id,
            plugin_version=activated.version,
            manifest_digest=activated.manifest_digest,
            schema=activated.manifest.settings_schema,
        )
        snapshot = configuration.read_settings(activated.plugin_id)
        return (
            activated,
            artifact,
            None if snapshot is None else plugin_settings_snapshot_result(snapshot),
        )


class _DetachedPlanningConfiguration:
    """Raw closed evidence for pure host validators; deliberately no session API."""

    def __init__(self, fixed):
        self.fixed = fixed

    def read_configuration(self, plugin_ids):
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_statuses_from_events,
        )

        wanted = frozenset(plugin_ids)
        if not wanted <= set(self.fixed.request.activation_plugin_ids):
            raise ValueError("Detached planner omitted an activation selector.")
        facts = tuple(
            value for value in self.fixed.activations if value.lifecycle.plugin_id in wanted
        )
        return (
            tuple(value.lifecycle for value in facts),
            activation_statuses_from_events(
                value.activation_event for value in facts if value.activation_event is not None
            ),
        )

    def read_settings(self, plugin_id):
        values = dict(self.fixed.authority.settings)
        if plugin_id not in values:
            raise ValueError("Detached planner omitted a settings selector.")
        return values[plugin_id]


def require_configuration_embedding_grant(*, configuration, storage, **identity):
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
    from branespace.kernel.domain.models.model_embedding import (
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
    )

    from .embedding_authority import require_embedding_grant, require_embedding_grant_record

    if type(configuration) is not _DetachedPlanningConfiguration:
        return require_embedding_grant(storage=storage, selected=configuration.storage, **identity)
    scope = identity["authority_scope"]
    grant = ScopedPermissionGrant(
        identity["caller_plugin_id"],
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
        scope.schema_id,
        scope.digest,
    )
    values = tuple(
        value for value in configuration.fixed.authority.scoped_grants if value.selector == grant
    )
    if len(values) != 1:
        raise ValueError("Detached planner omitted the embedding authority selector.")
    return require_embedding_grant_record(
        record=effective_scoped_grant(
            configuration.fixed.request.history, values[0].record, values[0].event_revision
        ),
        grant=grant,
        authority_scope=scope,
        binding_digest=identity["binding_digest"],
    )


def owned_planning_request(planner, record, prepared, current_request):
    """Exact local text selectors for the existing callback-free read owner.

    A replaced provider-plan callable retains its original arguments and readers.
    This request contains no source/count selectors and authorizes no action.
    """
    from inspect import getattr_static
    from types import MethodType

    from branespace.app.runtime.plugins.sources import (
        discover_activation_manifest_candidates,
        discover_source_plugins,
    )
    from branespace.kernel.domain.extensions.relevance_declarations import (
        MAX_ACTIVATED_RELEVANCE_SOURCES,
    )
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
    from branespace.kernel.domain.models.model_embedding import (
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
    )
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
    from branespace.kernel.ports.relevance.planning_current import ProjectionPlanningCurrentRequest

    from ..maintenance.contracts import PreparedRelevanceHostProjection
    from ..maintenance.planning import RelevanceHostProjectionPlanner
    from ..sources.canonical import is_message_source
    from .production import _ORIGINAL_PLAN_REVALIDATOR, _ProductionRelevanceResolver

    if type(planner) is not RelevanceHostProjectionPlanner:
        return None
    method = getattr_static(planner, "_revalidate_provider_plan", None)
    if type(method) is not MethodType or method.__func__ is not _ORIGINAL_PLAN_REVALIDATOR:
        return None
    resolver = method.__self__
    if (
        type(resolver) is not _ProductionRelevanceResolver
        or getattr_static(type(resolver), "revalidate_provider_plan")
        is not _ORIGINAL_PLAN_REVALIDATOR
    ):
        return None
    if prepared is None and current_request is None:
        from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
            relevance_host_projection_maintenance_grant,
        )
        from branespace.kernel.domain.relevance.message_source import (
            MESSAGE_SOURCE_AUTHORITY_ID,
            MESSAGE_SOURCE_CORPUS_ID,
            MESSAGE_SOURCE_PLUGIN_ID,
        )

        from .embedding_plans import (
            _PLANNING_SELECTOR_PROGRAMS,
            ProjectionEmbeddingPlanBindings,
            _SelectedEmbedding,
        )

        bindings = getattr_static(resolver, "_embedding_bindings", None)
        if type(bindings) is not ProjectionEmbeddingPlanBindings or any(
            getattr_static(bindings, name, None) is not original
            for name, original in _PLANNING_SELECTOR_PROGRAMS
        ):
            return None
        selected = bindings.planning_selection()
        payload = record.authorization.payload
        if (
            type(selected) is not _SelectedEmbedding
            or selected.compatible_promoted_generation is not None
            or selected.binding.connection_type_id is not None
            or (
                payload["source_plugin_id"],
                payload["source_authority_id"],
                payload["source_corpus_id"],
            )
            != (MESSAGE_SOURCE_PLUGIN_ID, MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID)
        ):
            return None
        binding, scope = selected.binding, selected.authority_scope
        source_plugin_id = payload["source_plugin_id"]
        maintenance_grant = relevance_host_projection_maintenance_grant(
            authority_scope_digest=payload["maintenance_authority_scope_digest"],
        )
    else:
        if (
            current_request is None
            or type(prepared) is not PreparedRelevanceHostProjection
            or not is_message_source(prepared.source)
            or prepared.embedding_preplan.compatible_promoted_generation is not None
            or prepared.provider_plan.document_embedding_child.binding.connection_type_id
            is not None
        ):
            return None
        child = prepared.provider_plan.document_embedding_child
        binding, scope = child.binding, child.authority_scope
        source_plugin_id = prepared.source.source_plugin_id
        maintenance_grant = prepared.maintenance_authority_scope.grant
    discovery = discover_source_plugins(planner._plugin_source_roots)
    candidates = discover_activation_manifest_candidates(discovery)
    declaring_ids = {
        value.plugin_id
        for value in candidates
        if value.manifest is not None
        and (value.manifest.semantic_facets or value.manifest.domain_record_types)
    }
    settings_ids = tuple(
        sorted(
            {
                source_plugin_id,
                binding.caller_plugin_id,
                binding.provider_plugin_id,
            }
        )
    )
    activation_ids = tuple(sorted(declaring_ids | set(settings_ids)))
    if len(activation_ids) > MAX_ACTIVATED_RELEVANCE_SOURCES + 3:
        return None  # Optional finite composition must not bound the inert source catalog.
    publication = resolver._mounted_runtime.loading_result._publication_metadata
    if publication is None:
        return None
    return ProjectionPlanningCurrentRequest(
        planner._storage.history,
        planner._storage.principal,
        record,
        RuntimeAuthorityRequest(
            planner._storage.history,
            (publication.cursor,),
            settings_ids,
            (
                maintenance_grant,
                ScopedPermissionGrant(
                    binding.caller_plugin_id,
                    MODEL_EMBED_CAPABILITY_NAME,
                    MODEL_EMBED_REQUIRED_RISK_CLASS,
                    scope.schema_id,
                    scope.digest,
                ),
            ),
            include_identity=True,
        ),
        activation_ids,
        operation=current_request,
    )


def try_revalidate_text_operation(
    planner,
    *,
    record,
    prepared,
    operation,
    require_exact_target,
    items=(),
    tombstones=(),
):
    return (
        _try_revalidate_text_plan(
            planner,
            record=record,
            prepared=prepared,
            operation=operation,
            require_exact_target=require_exact_target,
            items=items,
            tombstones=tombstones,
        )
        is not None
    )


def try_revalidate_settled_text(planner, *, record, prepared, require_maintenance_authorization):
    """Fresh post-commit planning; an unrecognized or changed pure plan falls back."""
    from ..maintenance.service import RelevanceHostProjectionMaintenanceService

    method = require_maintenance_authorization
    owner = getattr(method, "__self__", None)
    if (
        type(owner) is not RelevanceHostProjectionMaintenanceService
        or getattr(method, "__func__", None)
        is not RelevanceHostProjectionMaintenanceService._require_authorization
        or owner._planner is not planner
    ):
        return None
    return _try_revalidate_text_plan(planner, record=record, prepared=prepared)


def _try_revalidate_text_plan(
    planner,
    *,
    record,
    prepared,
    operation=None,
    require_exact_target=False,
    items=(),
    tombstones=(),
):
    """Closed candidate for known pure planning and ordinary live text evidence.

    None preserves the original callback-bearing path. No callback supplied by
    a provider or caller is accepted, replaced, or invoked by this acquisition.
    """
    from branespace.app.runtime.plugins.sources import (
        discover_activation_manifest_candidates,
        discover_source_plugins,
    )
    from branespace.kernel.domain.extensions.relevance_declarations import (
        MAX_ACTIVATED_RELEVANCE_SOURCES,
    )
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
    from branespace.kernel.domain.models.model_embedding import (
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
    )
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
    from branespace.kernel.ports.relevance.planning_current import (
        ProjectionPlanningCurrentFacts,
        ProjectionPlanningCurrentRequest,
        ProjectionPlanningMessageRequest,
    )

    from ..maintenance.contracts import PreparedRelevanceHostProjection
    from ..maintenance.planning import RelevanceHostProjectionPlanner
    from ..persistence.current_operation import current_operation_request
    from ..sources.canonical import is_message_source
    from .production import _ProductionRelevanceResolver

    method = planner._revalidate_provider_plan
    resolver = getattr(method, "__self__", None)
    if (
        type(planner) is not RelevanceHostProjectionPlanner
        or type(resolver) is not _ProductionRelevanceResolver
        or getattr(method, "__func__", None)
        is not _ProductionRelevanceResolver.revalidate_provider_plan
        or type(prepared) is not PreparedRelevanceHostProjection
        or not is_message_source(prepared.source)
        or any(
            value["target"]["brane_id"] not in {item["target"]["brane_id"] for item in items}
            for value in tombstones
        )
        or prepared.embedding_preplan.compatible_promoted_generation is not None
        or prepared.provider_plan.document_embedding_child.binding.connection_type_id is not None
        or any("document_material" in item for item in items)
        or not resolver._embedding_bindings.has_retained_binding(include_prepared=True)
    ):
        return None
    child = prepared.provider_plan.document_embedding_child
    discovery = discover_source_plugins(planner._plugin_source_roots)
    candidates = discover_activation_manifest_candidates(discovery)
    declaring_ids = {
        value.plugin_id
        for value in candidates
        if value.manifest is not None
        and (value.manifest.semantic_facets or value.manifest.domain_record_types)
    }
    settings_ids = tuple(
        sorted(
            {
                prepared.source.source_plugin_id,
                child.binding.caller_plugin_id,
                child.binding.provider_plugin_id,
            }
        )
    )
    activation_ids = tuple(sorted(declaring_ids | set(settings_ids)))
    if len(activation_ids) > MAX_ACTIVATED_RELEVANCE_SOURCES + 3:
        return None  # Keep the ordinary post-settlement planner for a larger inert catalog.
    publication = resolver._mounted_runtime.loading_result._publication_metadata
    if publication is None:
        raise ValueError("Detached planner runtime publication is unavailable.")
    grant = ScopedPermissionGrant(
        child.binding.caller_plugin_id,
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
        child.authority_scope.schema_id,
        child.authority_scope.digest,
    )
    request = ProjectionPlanningCurrentRequest(
        planner._storage.history,
        planner._storage._principal,
        record,
        RuntimeAuthorityRequest(
            planner._storage.history,
            (publication.cursor,),
            settings_ids,
            (prepared.maintenance_authority_scope.grant, grant),
            include_identity=True,
        ),
        activation_ids,
        operation=None if operation is None else current_operation_request(record),
        messages=ProjectionPlanningMessageRequest(
            tuple(sorted({item["target"]["brane_id"] for item in items})),
            operation.target_corpus_revision
            if operation is not None and require_exact_target
            else None,
        ),
    )
    attempt = resolver._embedding_bindings._active_attempt()
    expected = attempt.planning_fixed
    if expected is not None and expected.request != request:
        expected = None
    # An old raw DTO is only comparison input. Rerun policy before counting,
    # then require complete equality in the source acquisition's own snapshot.
    if (
        expected is not None
        and _validate_closed_planning_fixed(
            planner,
            resolver,
            expected,
            discovery,
            record,
            prepared,
            operation,
        )
        is None
    ):
        return None
    for _ in range(2):
        observed = planner._storage.provider.projection_planning_currentness_facts(
            request,
            expected_fixed=expected,
        )
        if (
            type(observed) is not ProjectionPlanningCurrentFacts
            or observed.fixed.request != request
        ):
            raise ValueError("Detached planner returned foreign acquisition evidence.")
        selected = _validate_closed_planning_fixed(
            planner,
            resolver,
            observed.fixed,
            discovery,
            record,
            prepared,
            operation,
        )
        if selected is None:
            return None
        expected = observed.fixed
        if observed.source is not None:
            if operation is not None:
                _validate_closed_text_source(
                    observed.source, request, operation, require_exact_target
                )
            current = _validate_closed_ranking(
                planner, resolver, record, prepared, selected, observed.source
            )
            if current is None:
                return None
            attempt.planning_fixed = expected
            return current
    raise RelevanceHostProjectionMaintenanceUnavailable(
        "Relevance planning changed during validation."
    )


def _validate_closed_planning_fixed(
    planner, resolver, fixed, discovery, record, prepared, operation
):
    from branespace.app.services.extensions.domain_records.catalog import (
        domain_record_types_from_activated,
    )
    from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
    from branespace.kernel.domain.governance.identity import PrincipalScope

    from ..maintenance.authorization import (
        require_projection_operation_current,
        require_relevance_host_projection_maintenance_grant_record,
    )
    from ..maintenance.contracts import RelevanceHostProjectionRouteDrifted
    from ..sources.canonical import resolve_canonical_source_authority
    from ..sources.catalog import (
        read_relevance_catalog_configuration,
        relevance_sources_from_activated,
    )
    from ..sources.coordinates import build_core_local_relevance_source_coordinate
    from ..sources.routes import RelevanceRouteResolutionState, resolve_relevance_route

    identity = fixed.authority.identity
    if identity is None or PrincipalScope(identity.principal_id, identity.private_space_id) != (
        fixed.request.principal
    ):
        raise RelevanceHostProjectionRouteDrifted("Personal source authority changed.")
    configuration = _DetachedPlanningConfiguration(fixed)
    candidates, records, statuses = read_relevance_catalog_configuration(
        discovery,
        None,
        configuration.read_configuration,
    )
    activated = currently_activated_plugin_manifests(
        lifecycle_records=records,
        activation_candidates=candidates,
        activation_statuses=statuses,
    )
    sources = relevance_sources_from_activated(activated, statuses)
    declarations = domain_record_types_from_activated(activated)
    source = next(
        (value for value in sources if value.source_plugin_id == prepared.source.source_plugin_id),
        None,
    )
    if source != prepared.source or any(
        value.declaring_plugin_id == source.source_plugin_id for value in declarations
    ):
        raise RelevanceHostProjectionRouteDrifted("Canonical text source declaration changed.")
    authority = resolve_canonical_source_authority(
        app_home=planner._app_home,
        source=source,
        records=(),
    )
    selection = planner._provider_selection(
        selected_kind=authority.mode.kind,
        route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
    )
    route = resolve_relevance_route(
        source=source,
        selected_authority=authority,
        mounted_runtime=planner._mounted_runtime,
        provider_selection=selection,
    )
    if (
        route.state is not RelevanceRouteResolutionState.RESOLVED
        or route.sealed_route != prepared.sealed_route
    ):
        raise RelevanceHostProjectionRouteDrifted("Canonical text route changed.")
    coordinate = build_core_local_relevance_source_coordinate(
        source=source,
        selected_authority=authority,
        sealed_route=route.sealed_route,
        corpus_revision=prepared.source_coordinate.corpus_revision,
    )
    authorization = planner._authorization_from_inputs(
        source=source,
        records=(),
        inputs=(
            authority,
            route.sealed_route,
            coordinate,
            record.authorization.target_generation.generation,
            fixed.promoted,
            None,
        ),
        embedding_preplan=prepared.embedding_preplan,
    )
    if authorization.maintenance_authority_scope != prepared.maintenance_authority_scope:
        raise RelevanceHostProjectionRouteDrifted("Canonical maintenance authority changed.")
    if fixed.promoted is not None and fixed.promoted.maintenance_route_digest != (
        coordinate.maintenance_route_digest(route.sealed_route)
    ):
        return None  # Compatibility retains its separate callback-bearing protocol.
    maintenance = fixed.authority.scoped_grants[0]
    require_relevance_host_projection_maintenance_grant_record(
        record=effective_scoped_grant(
            fixed.request.history, maintenance.record, maintenance.event_revision
        ),
        authority_scope=prepared.maintenance_authority_scope,
    )
    if operation is not None:
        require_projection_operation_current(
            record=record,
            operation=operation,
            durable=fixed.durable,
            frozen=fixed.frozen,
            job=fixed.job,
            abandoned=fixed.abandoned,
            retirement=False,
            recovery=False,
        )
    if (
        not resolver._embedding_bindings.has_retained_binding()
        and resolver._select_embedding(
            sealed_route=route.sealed_route,
            source_coordinate=authorization.source_coordinate,
            generation=authorization.generation,
            configuration=configuration,
        )
        is None
    ):
        return None
    selected = resolver._revalidate_embedding_preplan(
        sealed_route=route.sealed_route,
        source_coordinate=authorization.source_coordinate,
        generation=authorization.generation,
        embedding_preplan=prepared.embedding_preplan,
        configuration=configuration,
    )
    return None if selected is None else (selected, authorization)


def _validate_closed_text_source(source, request, operation, require_exact_target):
    target, current = operation.target_corpus_revision, source.corpus_revision
    growth = (
        request.messages.growth_after_revision == target
        and current > target
        and len(source.growth) == current - target
        and all(
            value.corpus_revision == target + index
            and value.source.eligible
            and value.event_sequence == value.source.source_event_sequence
            and value.source.changed_event_sequence == value.source.source_event_sequence
            for index, value in enumerate(source.growth, 1)
        )
    )
    if current < target or require_exact_target and current != target and not growth:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "Relevance source target is no longer exact."
        )
    conversations = dict(source.conversations)
    if any(
        message is None
        or not message.eligible
        or conversations.get(message.conversation_id) is None
        for _, message in source.messages
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "Personal relevance message is unavailable."
        )


def _validate_closed_ranking(planner, resolver, record, prepared, selection, source):
    from dataclasses import replace

    from branespace.kernel.ports.relevance.native_vector_layouts import supports_message_text_layout

    from ..maintenance.contracts import (
        RelevanceHostProjectionRouteDrifted,
        record_matches_prepared,
        same_prepared_execution,
    )

    selected, authorization = selection
    authorization = replace(
        authorization,
        source_coordinate=replace(
            authorization.source_coordinate,
            corpus_revision=source.corpus_revision,
        ),
    )
    capabilities = (
        source.index_capabilities
        if (
            resolver._native_vector_layouts is not None
            and supports_message_text_layout(prepared.source_coordinate.facet_set)
        )
        else ()
    )
    supported = tuple(
        value for value in capabilities if value.supports(selected.binding.vector_space)
    )
    if capabilities and not supported:
        raise RelevanceHostProjectionMaintenanceUnavailable("Storage index profile changed.")
    request = resolver._base_request(
        phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
        sealed_route=prepared.sealed_route,
        source_coordinate=authorization.source_coordinate,
        generation=prepared.provider_plan.ranking_descriptor.index_generation,
        facts=selected.facts,
        selection_digest=selected.selection_digest,
        selected_embedding_target=selected.target,
        embedding_binding_digest=selected.binding.digest,
        vector_space=selected.binding.vector_space,
        storage_index_capabilities=supported,
        source_item_upper_bound=source.counts[0] * len(prepared.source.semantic_facets),
        expected_ranking_descriptor=None,
        retained_vector_space_digest=None,
    )
    descriptor = resolver._embedding_bindings.retained_ranking(
        resolver=resolver,
        facts=selected.facts,
        request=request,
    )
    if descriptor is None:
        return None
    current = planner._prepare_from_provider_plan(
        authorization,
        provider_plan(selected, prepared.embedding_preplan, descriptor),
    )
    if not record_matches_prepared(record, current) or not same_prepared_execution(
        prepared, current
    ):
        raise RelevanceHostProjectionRouteDrifted("Relevance projection execution facts drifted.")
    return current
