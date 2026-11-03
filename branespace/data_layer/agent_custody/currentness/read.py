"""Callback-free acquisition of the selected operation's complete raw facts.

The provider owns the read boundary and native cleanup. No session, callback,
allow decision, local-object handle or process-local index lock crosses it.
"""

from dataclasses import replace
from importlib import import_module

from branespace.data_layer.agent_custody.context_currentness.read import read_context_currentness
from branespace.data_layer.agent_custody.currentness.attachments import acquire_attachments
from branespace.data_layer.agent_custody.currentness.grants import (
    _GRANTS_PER_STATEMENT,
    acquire_grants,
    decode_grant_records,
    grant_query_parts,
)
from branespace.data_layer.agent_custody.currentness.parents import _read, acquire_parents
from branespace.data_layer.agent_custody.currentness.profiles import (
    decode_current_profiles,
    profile_query_parts,
)
from branespace.data_layer.agent_custody.currentness.retention import (
    current_facts,
    discard,
    known_facts,
    remember,
    retained_model_facts,
)
from branespace.data_layer.agent_custody.currentness.turns import (
    acquire_steering_inputs,
    acquire_turns,
)
from branespace.data_layer.transactions.observations import (
    detached,
    retained_currentness_acquisition,
)
from branespace.data_layer.transactions.phase import owned_storage_phase, read_history_pin
from branespace.data_layer.transactions.query_parts import (
    preparation_frontier_part,
    statement,
    unchanged_preparation_frontiers,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolNativeCurrentnessRequest,
)


def _read_model_facts(session, request, *, dialect, graph_adapter):
    # This operation owns the complete query plan. The original profile/grant
    # decoders consume its rows; repository getters do not open sub-observations.
    native_profiles = import_module(
        "branespace.data_layer.sqlite.agents.sequential_presets.current"
        if dialect == "sqlite" else f"branespace.data_layer.{dialect}.agents.profiles.reads"
    )
    selected_grants = request.grants[:_GRANTS_PER_STATEMENT]
    frontiers = ((request.profile_cursor, False), (request.runtime_cursor, True))
    metadata_parts = (
        *profile_query_parts((request.expected_profile.preset_id,), dialect=dialect,
                             event_match=native_profiles.PROFILE_EVENT_MATCH),
        *grant_query_parts(selected_grants, dialect=dialect),
        *(preparation_frontier_part(cursor, index, runtime_only=runtime_only,
                                   dialect=dialect, namespace="model_preparation")
          for index, (cursor, runtime_only) in enumerate(frontiers)),
    )
    metadata_bound = 38 + len(selected_grants)
    acquired = graph_adapter.acquire_currentness(session, request)
    if acquired is NotImplemented:
        job, run, delegation, moves, prefix = acquire_parents(session, request, dialect=dialect)
        turn, private = acquire_turns(session, request)
        identity = session.local_identity.read()
        ownership = session.ownership.get_owned(
            request.expected_turn.conversation_id, request.expected_principal,
        )
    else:
        graph, private, ownership = acquired
        job, run, delegation = graph.parents
        moves, prefix, turn, identity = graph.moves, graph.move_prefix, graph.turn, graph.identity
    # Keep these two bounded sets separate: joining all metadata columns onto
    # every graph row increases native preparation and Python materialization.
    sql, parameters = statement(metadata_parts, dialect=dialect, maximum_rows=metadata_bound)
    records = _read(session._connection, sql, parameters, dialect=dialect, bound=metadata_bound)
    attachments = acquire_attachments(session, request)
    steering_inputs = acquire_steering_inputs(session, request)
    profile, grants, profile_changes, runtime_changes = _decode_metadata(
        session, request, records, dialect=dialect, native_profiles=native_profiles,
        selected_grants=selected_grants, frontiers=frontiers,
    )
    return FunctionToolCurrentnessFacts(
        request, request.history, job, run, delegation, moves, prefix, turn, identity,
        private, ownership, attachments, profile, grants, profile_changes, runtime_changes,
        steering_inputs=steering_inputs,
    )


def _decode_metadata(session, request, records, *, dialect, native_profiles, selected_grants, frontiers):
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
    _, profile = next(decode_current_profiles(
        session.agent_profile_presets, (request.expected_profile.preset_id,), profiles,
        event_decoder=native_profiles.event_from_row if dialect == "sqlite" else native_profiles._event,
    ))
    grants = decode_grant_records(selected_grants, grant_rows, dialect=dialect)
    grants += acquire_grants(session, request.grants[len(selected_grants):], dialect=dialect)
    phase = owned_storage_phase(session.transactions, None)
    if phase is None or phase.session is not session or phase.observation.history != request.history:
        raise TransactionScopeError("Selected Run metadata lost its original acquisition.")
    phase.require_scope(None)
    if unchanged_preparation_frontiers(frontiers, frontier_rows, phase.observation,
                                       namespace="model_preparation"):
        changes = ProfilePreparationChanges(phase.observation.cursor, frozenset(), False, None)
        return profile, grants, changes, changes
    # A real configuration change needs its original bounded payload decoder.
    # Keep the same native snapshot and return its full invalidation semantics.
    return (
        profile, grants,
        session.preparation_changes.read(cursor=request.profile_cursor),
        session.preparation_changes.read(cursor=request.runtime_cursor, runtime_only=True),
    )


def acquire_function_tool_currentness(
    provider, request, *, dialect, graph_adapter, context_graph_adapter,
):
    if type(request) not in (FunctionToolCurrentnessRequest, FunctionToolNativeCurrentnessRequest):
        raise ValueError("function_tool_currentness_request_invalid")
    # Detach mutable domain payloads before entering native custody. Validation
    # is repeated so a modified caller mapping cannot evade the typed boundary.
    request = detached(request)
    request.__post_init__()
    expected_history = read_history_pin(provider.expected_history, request.history)
    known = known_facts(provider, request, dialect=dialect)
    def reuse(observation, namespace, clock):
        if clock is None:
            discard(known)
            return None
        return current_facts(known, request, observation, namespace, clock)

    result = None
    try:
        with retained_currentness_acquisition(
            provider, history=expected_history, dialect=dialect,
            reuse=None if known is None else reuse,
        ) as (session, history, clock, retained):
            if history != request.history:
                raise TransactionScopeError("Selected Run facts belong to another history.")
            if retained is not None:
                result = retained
            else:
                model_request = request if request.context is None else replace(request, context=None)
                model = None if request.context is None else retained_model_facts(
                    session, provider, model_request, clock, dialect=dialect,
                )
                if model is None:
                    model = _read_model_facts(session, model_request, dialect=dialect, graph_adapter=graph_adapter)
                context = None if request.context is None else read_context_currentness(
                    session, request.context, dialect=dialect, graph_adapter=context_graph_adapter,
                )
                result = replace(model, request=request, context=context)
                if context is not None:
                    remember(session, model_request, model, clock)
                remember(session, request, result, clock)
    except BaseException:
        if known is not None:
            discard(known)
        raise
    # No result escapes failed commit/read confirmation or physical cleanup.
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Selected Run facts cleanup is unconfirmed.")
    return result
