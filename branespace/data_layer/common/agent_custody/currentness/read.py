"""Callback-free acquisition of the selected operation's complete raw facts.

The provider owns the read boundary and native cleanup. No session, callback,
allow decision, local-object handle or process-local index lock crosses it.
"""

from dataclasses import replace
from importlib import import_module

from branespace.data_layer.common.agent_custody.context_currentness.read import (
    read_context_currentness,
)
from branespace.data_layer.common.agent_custody.currentness.attachments import acquire_attachments
from branespace.data_layer.common.agent_custody.currentness.grants import (
    _GRANTS_PER_STATEMENT,
    acquire_grants,
    decode_grant_records,
    grant_query_parts,
)
from branespace.data_layer.common.agent_custody.currentness.parents import _read, acquire_parents
from branespace.data_layer.common.agent_custody.currentness.profiles import (
    decode_current_profiles,
    profile_query_parts,
)
from branespace.data_layer.common.agent_custody.currentness.retention import (
    current_facts,
    discard,
    known_facts,
    remember,
    retained_model_facts,
)
from branespace.data_layer.common.agent_custody.currentness.turns import (
    acquire_steering_inputs,
    acquire_turns,
)
from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_readers import (
    _authority_settings_decode,
    _authority_settings_parts,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    retained_currentness_acquisition,
)
from branespace.data_layer.common.transactions.phase import owned_storage_phase
from branespace.data_layer.common.transactions.query_parts import (
    preparation_frontier_part,
    statement,
    unchanged_preparation_frontiers,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.catalog_operations import PublicSavedBindingFacts
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
    PublicCatalogCompositionUnsupported,
)


def _metadata_plan(request, dialect, *, grant_selectors=None, settings_ids=None):
    # This operation owns the complete query plan. The original profile/grant
    # decoders consume its rows; repository getters do not open sub-observations.
    native_profiles = import_module(
        "branespace.data_layer.sqlite.agents.sequential_presets.current"
        if dialect == "sqlite"
        else f"branespace.data_layer.{dialect}.agents.profiles.reads"
    )
    settings_ids = request.settings_plugin_ids if settings_ids is None else settings_ids
    selected_settings = settings_ids[:8]
    selected_grants = (request.grants if grant_selectors is None else grant_selectors)[
        :_GRANTS_PER_STATEMENT
    ]
    frontiers = ((request.profile_cursor, False), (request.runtime_cursor, True))
    metadata_parts = (
        *profile_query_parts(
            (request.expected_profile.preset_id,),
            dialect=dialect,
            event_match=native_profiles.PROFILE_EVENT_MATCH,
        ),
        *grant_query_parts(selected_grants, dialect=dialect),
        *(
            _authority_settings_parts(plugin, i, dialect=dialect)
            for i, plugin in enumerate(selected_settings)
        ),
        *(
            preparation_frontier_part(
                cursor,
                index,
                runtime_only=runtime_only,
                dialect=dialect,
                namespace="model_preparation",
            )
            for index, (cursor, runtime_only) in enumerate(frontiers)
        ),
    )
    metadata_bound = 38 + len(selected_grants) + len(selected_settings)
    return (
        native_profiles,
        selected_settings,
        selected_grants,
        frontiers,
        metadata_parts,
        metadata_bound,
    )


def _read_model_facts(session, request, *, dialect, graph_adapter):
    native_profiles, _, selected_grants, frontiers, metadata_parts, metadata_bound = _metadata_plan(
        request, dialect
    )
    settings_ids = request.settings_plugin_ids
    acquired = graph_adapter.acquire_currentness(session, request)
    if acquired is NotImplemented:
        job, run, delegation, moves, prefix = acquire_parents(session, request, dialect=dialect)
        turn, private = acquire_turns(session, request)
        identity = session.local_identity.read()
        ownership = session.ownership.get_owned(
            request.expected_turn.conversation_id,
            request.expected_principal,
        )
    else:
        graph, private, ownership = acquired
        job, run, delegation = graph.parents
        moves, prefix, turn, identity = graph.moves, graph.move_prefix, graph.turn, graph.identity
    # Keep these two bounded sets separate: joining all metadata columns onto
    # every graph row increases native preparation and Python materialization.
    sql, parameters = statement(metadata_parts, dialect=dialect, maximum_rows=metadata_bound)
    records = _read(session._connection, sql, parameters, dialect=dialect, bound=metadata_bound)
    settings = []
    for offset in range(0, len(settings_ids), 8):
        plugins = settings_ids[offset : offset + 8]
        if offset:
            parts = tuple(
                _authority_settings_parts(plugin, i, dialect=dialect)
                for i, plugin in enumerate(plugins)
            )
            sql, parameters = statement(parts, dialect=dialect, maximum_rows=len(plugins))
            group = _read(session._connection, sql, parameters, dialect=dialect, bound=len(plugins))
        else:
            group = [row for row in records if row["record_role"].startswith("authority_settings_")]
            records = [
                row for row in records if not row["record_role"].startswith("authority_settings_")
            ]
        if len(group) != len(plugins):
            raise TransactionScopeError("Selected Run settings are incomplete.")
        settings.extend(
            (
                plugin,
                _authority_settings_decode(
                    [row for row in group if row["record_role"] == f"authority_settings_{i}_row"],
                    plugin,
                    i,
                    dialect=dialect,
                ),
            )
            for i, plugin in enumerate(plugins)
        )
    attachments = acquire_attachments(session, request)
    steering_inputs = acquire_steering_inputs(session, request)
    profile, grants, profile_changes, runtime_changes = _decode_metadata(
        session,
        request,
        records,
        dialect=dialect,
        native_profiles=native_profiles,
        selected_grants=selected_grants,
        frontiers=frontiers,
    )
    reviewed_digest = None
    if (reviewed_scope := getattr(request, "reviewed_model_scope", None)) is not None:
        from branespace.kernel.services.permissions.native_tool_checks import (
            observed_model_check_digest,
        )

        reviewed_digest = observed_model_check_digest(session, reviewed_scope)
    return FunctionToolCurrentnessFacts(
        request,
        request.history,
        job,
        run,
        delegation,
        moves,
        prefix,
        turn,
        identity,
        private,
        ownership,
        attachments,
        profile,
        grants,
        profile_changes,
        runtime_changes,
        steering_inputs=steering_inputs,
        reviewed_model_digest=reviewed_digest,
        settings=tuple(settings),
    )


def _decode_metadata(
    session, request, records, *, dialect, native_profiles, selected_grants, frontiers
):
    profile, grants, frontier_rows = _decode_profile_and_grants(
        session, request, records, dialect, native_profiles, selected_grants
    )
    grants += acquire_grants(session, request.grants[len(selected_grants) :], dialect=dialect)
    phase = owned_storage_phase(session.transactions, None)
    if (
        phase is None
        or phase.session is not session
        or phase.observation.history != request.history
    ):
        raise TransactionScopeError("Selected Run metadata lost its original acquisition.")
    phase.require_scope(None)
    if unchanged_preparation_frontiers(
        frontiers, frontier_rows, phase.observation, namespace="model_preparation"
    ):
        changes = ProfilePreparationChanges(phase.observation.cursor, frozenset(), False, None)
        return profile, grants, changes, changes
    # A real configuration change needs its original bounded payload decoder.
    # Keep the same native snapshot and return its full invalidation semantics.
    return (
        profile,
        grants,
        session.preparation_changes.read(cursor=request.profile_cursor),
        session.preparation_changes.read(cursor=request.runtime_cursor, runtime_only=True),
    )


def _decode_profile_and_grants(
    session, request, records, dialect, native_profiles, selected_grants
):
    profiles, grant_rows, frontier_rows = [], [], []
    for row in records:
        role = row["record_role"]
        if role in {"profile", "event", "binding"}:
            profiles.append(row)
        elif role.startswith("currentness_grant_"):
            grant_rows.append(row)
        elif role.startswith("model_preparation_"):
            frontier_rows.append(row)
        else:
            raise TransactionScopeError("Selected Run metadata has an unrequested owner.")
    _, profile = next(
        decode_current_profiles(
            session.agent_profile_presets,
            (request.expected_profile.preset_id,),
            profiles,
            event_decoder=native_profiles.event_from_row
            if dialect == "sqlite"
            else native_profiles._event,
        )
    )
    grants = decode_grant_records(selected_grants, grant_rows, dialect=dialect)
    return profile, grants, frontier_rows


def _closed_model_facts(provider, request, dialect, graph_adapter, context_adapter, known):
    """Read the current grant, profile, Run and turn in the same native statement."""
    from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
        model_context_parts,
        model_context_result,
    )
    from branespace.data_layer.common.transactions.admission import closed_fact_session
    from branespace.data_layer.common.transactions.fact_readers import (
        closed_components,
        closed_payload_rows,
        fixed_fact_program,
    )

    components = closed_components(provider, dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    history = request.history
    with closed_fact_session(provider, history, components) as session:
        selected = graph_adapter.model_selectors(request)
        plan = graph_adapter.selection_parts(session, selected, parents_request=request)
        if plan is NotImplemented:
            return NotImplemented
        _, graph_parts, graph_bound = plan
        context_parts, context_plan = (), None
        grant_selectors, settings_ids = request.grants, request.settings_plugin_ids
        if request.context is not None:
            context_plan = model_context_parts(session, request, graph_parts, context_adapter)
            if context_plan is NotImplemented:
                return NotImplemented
            context_parts = context_plan[0]
            authority = request.context.authority
            grant_selectors = tuple(dict.fromkeys((*grant_selectors, *authority.scoped_grants)))
            settings_ids = tuple(dict.fromkeys((*settings_ids, *authority.settings_plugin_ids)))
            if len(grant_selectors) > _GRANTS_PER_STATEMENT or len(settings_ids) > 8:
                return NotImplemented
        native_profiles, plugins, grants, frontiers, metadata, metadata_bound = _metadata_plan(
            request,
            dialect,
            grant_selectors=grant_selectors,
            settings_ids=settings_ids,
        )
        acquired = closed_payload_rows(
            session,
            components,
            history,
            (*graph_parts, *metadata, *context_parts),
            previous_clock=None if known is None else known[3].value.clock,
            retain=not (
                request.fresh_authority
                or request.context is not None
                and request.context.fresh_authority
            ),
            maximum_rows=256
            + graph_bound
            + metadata_bound
            + (0 if context_plan is None else context_plan[1][0] + 2),
        )
        if acquired is NotImplemented:
            return NotImplemented
        observation, clock, rows = acquired
        if known is not None:
            retained = current_facts(
                known, request, observation, session._fact_retention_scope.namespace, clock
            )
            if retained is not None:
                return retained
        graph_rows, metadata_rows, settings, context_rows = [], [], [], []
        for row in rows:
            role = row["record_role"]
            if role.startswith("authority_settings_"):
                settings.append(row)
            elif role in {"profile", "binding", "event"} or role.startswith(
                ("currentness_grant_", "model_preparation_")
            ):
                metadata_rows.append(row)
            elif context_plan is not None and role.startswith(("ctx_", "authority_cursor_")):
                context_rows.append(row)
            else:
                graph_rows.append(row)
                if context_plan is not None and role in ("iv_ownership", "iv_ownership_graph"):
                    context_rows.append(row)
        if len(graph_rows) > graph_bound or len(metadata_rows) + len(settings) > metadata_bound:
            raise TransactionScopeError("Selected Run acquisition exceeds its bounded evidence.")
        if len(settings) != len(plugins):
            raise TransactionScopeError("Selected Run settings are incomplete.")
        profile, grant_rows, frontier_rows = _decode_profile_and_grants(
            session, request, metadata_rows, dialect, native_profiles, grants
        )
        if not unchanged_preparation_frontiers(
            frontiers, frontier_rows, observation, namespace="model_preparation"
        ):
            return NotImplemented
        graph = graph_adapter._decode(graph_rows, selected, history, session.ownership, request)
        owned = graph_adapter.model_graph(session, request, selected, graph)
        if owned is NotImplemented:
            return NotImplemented
        graph, private, ownership = owned
        changes = ProfilePreparationChanges(observation.cursor, frozenset(), False, None)
        selected_settings = tuple(
            (
                plugin,
                _authority_settings_decode(
                    [
                        row
                        for row in settings
                        if row["record_role"] == f"authority_settings_{i}_row"
                    ],
                    plugin,
                    i,
                    dialect=dialect,
                ),
            )
            for i, plugin in enumerate(plugins)
        )
        model_request = request if context_plan is None else replace(request, context=None)
        model = FunctionToolCurrentnessFacts(
            model_request,
            history,
            *graph.parents,
            graph.moves,
            graph.move_prefix,
            graph.turn,
            graph.identity,
            private,
            ownership,
            (),
            profile,
            grant_rows[: len(request.grants)],
            changes,
            changes,
            settings=selected_settings[: len(request.settings_plugin_ids)],
        )
        result = model
        if context_plan is not None:
            context = model_context_result(
                session,
                request.context,
                context_adapter,
                context_plan,
                context_rows,
                observation,
                model,
                grant_rows,
                selected_settings,
            )
            if context is NotImplemented:
                return NotImplemented
            result = replace(model, request=request, context=context)
            if clock is not None:
                remember(session, model_request, model, clock, observation=observation)
        if clock is not None:
            remember(session, request, result, clock, observation=observation)
        return detached(result)


def acquire_function_tool_currentness(
    provider,
    request,
    *,
    dialect,
    graph_adapter,
    context_graph_adapter,
):
    if type(request) not in (FunctionToolCurrentnessRequest, FunctionToolMoveCurrentnessRequest):
        raise ValueError("function_tool_currentness_request_invalid")
    # Detach mutable domain payloads before entering native custody. Validation
    # is repeated so a modified caller mapping cannot evade the typed boundary.
    request = detached(request)
    request.__post_init__()
    original = request
    catalogs = request.public_catalogs if type(request) is FunctionToolCurrentnessRequest else ()
    if catalogs:
        request = replace(request, public_catalogs=())
    expected_history = read_history_pin(provider.expected_history, request.history)
    reviewed_scope = getattr(request, "reviewed_model_scope", None)
    fresh = (
        reviewed_scope is not None
        or request.fresh_authority
        or (request.context is not None and request.context.fresh_authority)
    )
    known = None if fresh else known_facts(provider, request, dialect=dialect)
    # The combined model query can terminate an Oracle session during routed execution.
    # Read its graph and authority in bounded parts within the same admitted snapshot.
    if (
        dialect != "oracle"
        and reviewed_scope is None
        and all(globals()[name] is original for name, original in _MODEL_READERS)
        and not catalogs
        and not request.expected_turn.attachments
        and not request.read_steering_inputs
        and len(request.grants) <= _GRANTS_PER_STATEMENT
        and len(request.settings_plugin_ids) <= 8
        and expected_history.transition_event_id is None
    ):
        try:
            result = _closed_model_facts(
                provider, request, dialect, graph_adapter, context_graph_adapter, known
            )
        except BaseException:
            if known is not None:
                discard(known)
            raise
        if result is not NotImplemented:
            return result

    def reuse(observation, namespace, clock):
        if clock is None:
            discard(known)
            return None
        return current_facts(known, request, observation, namespace, clock)

    result = None
    try:
        with retained_currentness_acquisition(
            provider,
            history=expected_history,
            dialect=dialect,
            reuse=None if known is None or catalogs else reuse,
        ) as (session, history, clock, retained):
            if history != request.history:
                raise TransactionScopeError("Selected Run facts belong to another history.")
            catalog_facts = _read_public_catalogs(session, catalogs, dialect=dialect)
            if catalog_facts is NotImplemented:
                result = NotImplemented
            elif retained is not None:
                result = retained
            else:
                # Catalog rows are never retained. The unchanged request may
                # reuse its existing raw backing only against this read's clock.
                result = (
                    retained_model_facts(session, provider, request, clock, dialect=dialect)
                    if catalogs and not fresh
                    else None
                )
                if result is None:
                    model_request = (
                        request if request.context is None else replace(request, context=None)
                    )
                    model = (
                        None
                        if fresh or request.context is None
                        else retained_model_facts(
                            session,
                            provider,
                            model_request,
                            clock,
                            dialect=dialect,
                        )
                    )
                    if model is None:
                        model = _read_model_facts(
                            session, model_request, dialect=dialect, graph_adapter=graph_adapter
                        )
                    context = (
                        None
                        if request.context is None
                        else read_context_currentness(
                            session,
                            request.context,
                            dialect=dialect,
                            graph_adapter=context_graph_adapter,
                            profile_fact=(
                                session.transactions._storage_phase,
                                model_request.expected_profile.preset_id,
                                model.profile,
                            ),
                        )
                    )
                    result = replace(model, request=request, context=context)
                    if context is not None and not fresh:
                        remember(session, model_request, model, clock)
                    if not fresh:
                        remember(session, request, result, clock)
    except BaseException:
        if known is not None:
            discard(known)
        raise
    # No result escapes failed commit/read confirmation or physical cleanup.
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Selected Run facts cleanup is unconfirmed.")
    if result is NotImplemented:
        raise PublicCatalogCompositionUnsupported
    return replace(result, request=original, public_catalogs=catalog_facts) if catalogs else result


def _read_public_catalogs(session, selectors, *, dialect):
    """Use only the admitted adapter's original optional reader, never a callback."""
    if not selectors:
        return ()
    if dialect not in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
        return NotImplemented
    module = import_module(
        "branespace.data_layer.sqlite.governance.connections.remote_catalog"
        if dialect == "sqlite"
        else f"branespace.data_layer.{dialect}.tools.catalog_operations"
    )
    readers, dependencies = module._SAVED_READERS
    cls, methods = readers[0]
    store = session.catalog_operations
    if (
        type(store) is not cls
        or cls.__getattribute__ is not object.__getattribute__
        or any("__getattr__" in base.__dict__ for base in cls.__mro__)
        or any(namespace.get(name) is not value for namespace, name, value in dependencies)
    ):
        return NotImplemented
    fields = object.__getattribute__(store, "__dict__")
    if any(cls.__dict__.get(name) is not method or name in fields for name, method in methods):
        return NotImplemented
    read = store.public_saved_binding_facts
    if (
        getattr(read, "__func__", None) is not dict(methods)["public_saved_binding_facts"]
        or getattr(read, "__self__", None) is not store
    ):
        return NotImplemented
    result = []
    for selector in selectors:
        facts = read(
            selector.revision,
            source_id=selector.source_id,
            readiness_revision=selector.readiness_revision,
            scope=None,
            selected_definitions=selector.selected_definitions,
        )
        if facts is NotImplemented:
            return NotImplemented
        if type(facts) is not PublicSavedBindingFacts:
            raise TransactionScopeError("Public catalog facts are malformed.")
        result.append(facts)
    return tuple(result)


# A substituted native participant owns its own read and cleanup behavior.
_MODEL_READERS = tuple(
    (name, globals()[name])
    for name in (
        "_read_model_facts",
        "acquire_grants",
        "acquire_parents",
        "acquire_turns",
        "acquire_attachments",
        "acquire_steering_inputs",
        "retained_currentness_acquisition",
        "read_context_currentness",
    )
)
