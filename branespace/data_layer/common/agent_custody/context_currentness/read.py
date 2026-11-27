"""Acquire one context owner's complete raw facts, with no host callback."""

from branespace.data_layer.common.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.common.agent_custody.context_currentness.retention import (
    current_facts,
    discard,
    known_facts,
    remember,
)
from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.fact_readers import (
    acquire_runtime_authority,
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    retained_currentness_acquisition,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
    ConversationContextFacts,
    ConversationContextSelector,
    RoutingContextFacts,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _owner_facts(session, request, *, graph=None, profile_fact=None):
    selected = request.owner
    if type(selected) is ConversationContextSelector:
        claimed, function_turn = selected.claimed, None
        if graph is not None:
            turn, function_turn = graph.turn, graph.function_turn
        elif claimed.command_origin == "remote.channel":
            function_turn = session.function_tool_turns.by_id(claimed.turn_id)
            turn = None
            if function_turn is not None:
                record = function_turn.turn
                records = session.personal_turns.list_for_conversation(
                    conversation_id=record.conversation_id,
                    after_sequence=record.accepted_event_sequence - 1,
                    limit=1,
                    principal_scope=request.principal,
                    allowed_profiles=(record.execution_profile,),
                )
                if len(records) != 1 or records[0] != record:
                    raise TransactionScopeError("Context turn contradicts private canonical facts.")
                turn = records[0]
        else:
            turn = session.personal_turns.get(
                claimed.turn_id,
                principal_scope=request.principal,
                allowed_profiles=(claimed.execution_profile,),
            )
        if graph is not None and getattr(graph, "profile", NotImplemented) is not NotImplemented:
            return ConversationContextFacts(turn, graph.profile, function_turn)
        profile = session.presets.get(claimed.selection.preset_id)
        if profile is None:
            profile = (
                profile_fact[1]
                if profile_fact is not None and profile_fact[0] == claimed.selection.preset_id
                else session.agent_profile_presets.get(claimed.selection.preset_id)
            )
        return ConversationContextFacts(turn, profile, function_turn)
    if graph is not None and graph.routing is not None:
        return graph.routing
    return RoutingContextFacts(
        session.routing_attempts.get(selected.attempt_id),
        session.routing_profiles.get(selected.profile.profile_id),
    )


def read_context_currentness(
    session, request, *, dialect, graph_adapter, scope=None, profile_fact=None
):
    """Read the complete context set inside its caller's fixed acquisition."""
    phase = session.transactions._storage_phase
    if (
        profile_fact is None
        and type(phase) is StorageObservationPhase
        and phase.session is session
        and phase.scope is scope
        and type(graph_adapter) is ContextGraphAdapter
        and all(globals().get(name) is value for name, value in _READ_PROGRAM)
    ):
        from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
            read_authority_and_context,
        )

        components = getattr(session, "_fact_components", None) or installed_fact_components(
            dialect
        )
        if fixed_fact_program(components) and graph_adapter.current_context_program(
            session, request
        ):
            session.require_coherent_read()
            session._require_read_participants()
            session.require_observed_history(request.history)
            combined = read_authority_and_context(
                session, request.authority, request, components, graph_adapter, phase=phase
            )
            if combined is not NotImplemented:
                authority, graph = combined
                session._require_read_participants()
                return ContextCurrentnessFacts(
                    request,
                    authority,
                    graph.ownership,
                    graph.conversation,
                    graph.creation,
                    graph.owner_facts(),
                )
    authority = acquire_runtime_authority(session, request.authority, dialect=dialect, scope=scope)
    # A surrounding metadata acquisition may have supplied the Agent preset
    # in this same snapshot. The model preset still has first precedence.
    if profile_fact is not None:
        phase = session.transactions._storage_phase
        if (
            type(profile_fact) is not tuple
            or len(profile_fact) != 3
            or type(phase) is not StorageObservationPhase
            or phase is not profile_fact[0]
            or phase.session is not session
            or phase.scope is not None
            or phase.observation.history != request.history
        ):
            raise TransactionScopeError("Composed profile facts lost their original read phase.")
        phase.require_scope(None)
        profile_fact = profile_fact[1:] if graph_adapter.current_profile_program(session) else None
    options = (
        {"profile_fact": profile_fact}
        if profile_fact is not None and type(graph_adapter) is ContextGraphAdapter
        else {}
    )
    graph = graph_adapter.acquire(session, request, identity=authority.identity, **options)
    if graph is NotImplemented:
        graph = None
        ownership = session.ownership.get_owned(request.conversation_id, request.principal)
        conversation = session.branes.get_brane(request.conversation_id)
        creation = (
            None if conversation is None else session.events.get_event(conversation.source_event_id)
        )
    else:
        ownership, conversation, creation = graph.ownership, graph.conversation, graph.creation
    return ContextCurrentnessFacts(
        request,
        authority,
        ownership,
        conversation,
        creation,
        _owner_facts(session, request, graph=graph, profile_fact=profile_fact),
    )


def read_context_writer_facts(session, request, *, scope, dialect, graph_adapter):
    """Join the original admitted read or writer; never acquire another lease."""
    if type(request) is not ContextCurrentnessRequest:
        raise ValueError("Context currentness requires exact typed selectors.")
    request = detached(request)
    request.__post_init__()
    transactions, phase = session.transactions, session.transactions._storage_phase
    if scope is None:
        if (
            type(phase) is not StorageObservationPhase
            or phase.scope is not None
            or transactions._scope is not None
            or phase.session is not session
        ):
            raise TransactionScopeError("Context facts require their original admitted read.")
        phase.require_scope(None)
        session.require_coherent_read()
        session.require_observed_history(request.history)
        components = getattr(session, "_fact_components", None) or installed_fact_components(
            dialect
        )
        fixed = (
            type(graph_adapter) is ContextGraphAdapter
            and graph_adapter.current_context_program(session, request)
            and fixed_fact_program(components)
            and all(globals().get(name) is value for name, value in _READ_PROGRAM)
        )
        checkpoint = phase.read_checkpoint(None) if fixed else phase.checkpoint(None)
        result = read_context_currentness(
            session,
            request,
            dialect=dialect,
            graph_adapter=graph_adapter,
        )
        if (
            fixed
            and graph_adapter.current_context_program(session, request)
            and fixed_fact_program(components)
            and all(globals().get(name) is value for name, value in _READ_PROGRAM)
        ):
            phase.require_read_unchanged(None, checkpoint)
        else:
            phase.require_unchanged(None, checkpoint)
        return detached(result)
    if (
        scope is None
        or transactions._scope is not scope
        or session._expected_history not in (None, request.history)
    ):
        raise TransactionScopeError("Context facts require their original writer.")
    session.require_participants(scope)
    checkpoint = transactions.phase_checkpoint(scope)
    result = read_context_currentness(
        session,
        request,
        dialect=dialect,
        graph_adapter=graph_adapter,
        scope=scope,
    )
    if session.transactions is not transactions or transactions._storage_phase is not phase:
        raise TransactionScopeError("Context facts lost their original writer.")
    transactions.require_phase_unchanged(scope, checkpoint)
    return detached(result)


def acquire_context_currentness(provider, request, *, dialect, graph_adapter):
    if type(request) is not ContextCurrentnessRequest:
        raise ValueError("Context currentness requires exact typed selectors.")
    request = detached(request)
    request.__post_init__()
    expected = read_history_pin(provider.expected_history, request.history)
    known = None if request.fresh_authority else known_facts(provider, request, dialect=dialect)

    def reuse(observation, namespace, clock):
        if clock is None:
            discard(known)
            return None
        return current_facts(known, request, observation, namespace, clock)

    try:
        if (
            type(graph_adapter) is ContextGraphAdapter
            and expected.transition_event_id is None
            and (
                type(request.owner) is not ConversationContextSelector
                or not request.owner.claimed.attachments
                and request.owner.claimed.command_origin != "remote.channel"
            )
            and all(globals().get(name) is value for name, value in _READ_PROGRAM)
        ):
            from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
                closed_context_facts,
            )
            from branespace.data_layer.common.transactions.fact_readers import closed_components

            components = closed_components(provider, dialect)
            if fixed_fact_program(components):
                result = closed_context_facts(provider, request, components, graph_adapter, known)
                if result is not NotImplemented:
                    return result
        with retained_currentness_acquisition(
            provider,
            history=expected,
            dialect=dialect,
            reuse=None if known is None else reuse,
        ) as (session, history, clock, retained):
            if history != request.history:
                raise TransactionScopeError("Context facts belong to another selected history.")
            if retained is not None:
                result = retained
            else:
                result = read_context_currentness(
                    session, request, dialect=dialect, graph_adapter=graph_adapter
                )
                if not request.fresh_authority:
                    remember(session, request, result, clock)
    except BaseException:
        if known is not None:
            discard(known)
        raise
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Context facts cleanup is unconfirmed.")
    return result


_READ_PROGRAM = tuple((name, value) for name, value in tuple(globals().items()) if callable(value))
