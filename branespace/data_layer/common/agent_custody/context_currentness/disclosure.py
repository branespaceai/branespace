"""Acquire a local model disclosure and the Context evidence for that same exit."""

from dataclasses import replace

from branespace.data_layer.common.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.common.transactions.fact_readers import (
    _closed_grant_admission,
    decode_runtime_authority_records,
    runtime_authority_inputs,
    runtime_authority_payload_parts,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.models.currentness import (
    ContextCurrentnessFacts,
    ContextCurrentnessRequest,
    ConversationContextFacts,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def acquire_model_disclosure(provider, request, context, *, dialect, graph_adapter):
    if (
        type(request) is not RuntimeAuthorityRequest
        or type(context) is not ContextCurrentnessRequest
        or request.history != context.history
        or not 1 <= len(request.scoped_grants) <= 4
        or request.permission_request is not None
    ):
        raise ValueError("Model disclosure requires exact Context and grant selectors.")
    context = detached(context)
    context.__post_init__()
    return _closed_grant_admission(
        provider, request, dialect=dialect, context=context, graph_adapter=graph_adapter
    )


def read_authority_and_context(
    session, authority, context, components, graph_adapter, *, phase=None
):
    """Acquire the selected permissions and the conversation graph at the same read boundary."""
    if type(graph_adapter) is not ContextGraphAdapter or authority.permission_request is not None:
        return NotImplemented
    selected = graph_adapter.disclosure_parts(session, context, current_phase=phase)
    if selected is NotImplemented:
        return NotImplemented
    graph_parts, plan = selected
    parts = (*runtime_authority_payload_parts(authority, components=components), *graph_parts)
    # A statement-visible owner must execute the whole acquisition in one
    # statement. Larger selections use the existing native snapshot path.
    if len(parts) + len(authority.runtime_cursors) - 1 > 16:
        return NotImplemented
    checkpoint = phase.read_checkpoint(phase.scope) if phase is not None else None
    rows, observations = runtime_authority_inputs(session, authority, components, parts)
    authority_rows, graph_rows = [], []
    for row in rows:
        role = row["record_role"]
        if role.startswith(("authority_", "identity_")):
            authority_rows.append(row)
        else:
            graph_rows.append(row)
    facts = decode_runtime_authority_records(
        authority,
        authority_rows,
        observations,
        components=components,
        permission_store=session.permissions,
    )
    graph = graph_adapter.disclosure_graph(session, context, facts.identity, plan, graph_rows)
    if graph is NotImplemented:
        return NotImplemented
    if graph.routing is None and graph.profile is NotImplemented:
        raise TransactionScopeError("Model disclosure lacks its selected Context profile.")
    if (
        phase is not None
        and graph.routing is None
        and graph.ownership is not None
        and graph.creation is not None
    ):
        from branespace.data_layer.common.agent_custody.context_currentness.conversation import (
            observe_conversation,
        )
        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            owned_resource_key,
        )
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )
        from branespace.data_layer.common.transactions.phase import read_observed_record
        from branespace.kernel.ports.models.currentness import (
            ConversationContextRead,
            ConversationContextReadFacts,
        )

        if phase.scope is None or fixed_writer_reads_excluded(session):
            phase.require_read_unchanged(phase.scope, checkpoint)
            view = ConversationContextRead(context.history, context.principal, context.owner)
            projection = ConversationContextReadFacts(
                view,
                facts.identity,
                graph.ownership,
                graph.conversation,
                graph.creation,
                ConversationContextFacts(graph.turn, graph.profile, graph.function_turn),
            )
            observe_conversation(session, view, lambda: projection)
            owner = session.ownership
            read_observed_record(
                owner,
                participant="ownership",
                key=owned_resource_key(owner, context.conversation_id, context.principal),
                read=lambda: (graph.ownership, graph.conversation),
            )
    return facts, graph


def read_disclosure(session, request, context, components, graph_adapter):
    original = context.authority
    merged = replace(
        original,
        runtime_cursors=tuple(dict.fromkeys((*request.runtime_cursors, *original.runtime_cursors))),
        scoped_grants=tuple(dict.fromkeys((*request.scoped_grants, *original.scoped_grants))),
    )
    result = read_authority_and_context(session, merged, context, components, graph_adapter)
    if result is NotImplemented:
        return NotImplemented
    facts, graph = result
    grants = {fact.selector: fact for fact in facts.scoped_grants}
    changes = dict(zip(merged.runtime_cursors, facts.runtime_changes, strict=True))
    leaf = replace(
        facts,
        request=request,
        scoped_grants=tuple(grants[key] for key in request.scoped_grants),
        runtime_changes=tuple(changes[key] for key in request.runtime_cursors),
        settings=(),
        identity=None,
    )
    authority = replace(
        facts,
        request=original,
        scoped_grants=tuple(grants[key] for key in original.scoped_grants),
        runtime_changes=tuple(changes[key] for key in original.runtime_cursors),
    )
    return leaf, ContextCurrentnessFacts(
        context,
        authority,
        graph.ownership,
        graph.conversation,
        graph.creation,
        graph.owner_facts(),
    )


def model_context_parts(session, model, model_graph_parts, adapter):
    """Select the Context exit's additional owners alongside the same private Run."""
    from branespace.data_layer.common.transactions.query_parts import preparation_frontier_part
    from branespace.kernel.domain.agents.sessions.personal_turns import require_profiles
    from branespace.kernel.ports.models.currentness import ConversationContextSelector

    request = model.context
    # FunctionToolCurrentnessRequest binds both selectors to the same acceptance
    # and worker generation. Context keeps the original claim while the Run
    # records dispatch. Each decoder checks the current rows against its own selector.
    if (
        type(adapter) is not ContextGraphAdapter
        or type(request.owner) is not ConversationContextSelector
        or request.principal != model.expected_principal
        or request.history != session._expected_history
        or not adapter.current_context_program(session, request)
    ):
        return NotImplemented
    preset_id = request.owner.claimed.selection.preset_id
    if preset_id != model.expected_profile.preset_id:
        return NotImplemented
    adapter._require_personal_history(session, request.history)
    require_profiles((request.owner.claimed.execution_profile,))
    parts, plan = adapter._projection_parts(session, request, None, (preset_id, None))
    # Only share the identical ownership selectors, including their bound values.
    if not all(part in model_graph_parts for part in parts[:2]):
        return NotImplemented
    cursors = tuple((cursor, True) for cursor in dict.fromkeys(request.authority.runtime_cursors))
    frontiers = tuple(
        preparation_frontier_part(
            cursor,
            index,
            runtime_only=True,
            dialect=adapter.dialect,
            namespace="authority_cursor",
            full_event=True,
        )
        for index, (cursor, _) in enumerate(cursors)
    )
    return (*parts[2:], *frontiers), plan, cursors


def model_context_result(
    session, request, adapter, selection, rows, observation, model, grants, settings
):
    from branespace.data_layer.common.transactions.fact_readers import require_runtime_frontiers
    from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
    from branespace.kernel.ports.governance.authority_storage import (
        RuntimeAuthorityFacts,
        RuntimeScopedGrantFacts,
    )

    _, plan, cursors = selection
    evidence, graph_rows = [], []
    for row in rows:
        (evidence if row["record_role"].startswith("authority_cursor_") else graph_rows).append(row)
    require_runtime_frontiers(cursors, evidence, observation)
    require_local_scope(model.identity, request.principal)
    if not adapter.current_context_program(session, request):
        raise TransactionScopeError("Context disclosure changed its native reader.")
    graph = adapter._decode_projection(
        session,
        request,
        model.identity,
        request.history,
        None,
        (plan[3], model.profile),
        plan,
        graph_rows,
    )
    if graph is NotImplemented:
        return NotImplemented
    if graph.profile is NotImplemented:
        raise TransactionScopeError("Current Context profile is unavailable.")
    authority = request.authority
    by_selector = {
        fact.selector: RuntimeScopedGrantFacts(fact.selector, fact.record, fact.event_revision)
        for fact in grants
    }
    by_plugin = dict(settings)
    facts = RuntimeAuthorityFacts(
        authority,
        (model.runtime_changes,) * len(authority.runtime_cursors),
        tuple((plugin, by_plugin[plugin]) for plugin in authority.settings_plugin_ids),
        tuple(by_selector[selector] for selector in authority.scoped_grants),
        None,
        model.identity,
    )
    return ContextCurrentnessFacts(
        request, facts, graph.ownership, graph.conversation, graph.creation, graph.owner_facts()
    )


def closed_context_facts(provider, request, components, graph_adapter, known):
    """Read the complete private Context and its authority at one statement boundary."""
    from branespace.data_layer.common.agent_custody.context_currentness.retention import (
        current_facts,
        remember,
    )
    from branespace.data_layer.common.transactions.admission import closed_fact_session
    from branespace.data_layer.common.transactions.fact_readers import (
        MAX_FACT_ROWS,
        closed_payload_rows,
        require_runtime_frontiers,
    )
    from branespace.data_layer.common.transactions.query_parts import preparation_frontier_part

    authority = request.authority
    cursors = tuple(dict.fromkeys(authority.runtime_cursors))
    additional = tuple((cursor, True) for cursor in cursors[1:])
    with closed_fact_session(provider, request.history, components) as session:
        selection = graph_adapter.disclosure_parts(session, request)
        if selection is NotImplemented:
            return NotImplemented
        graph_parts, plan = selection
        parts = (
            *runtime_authority_payload_parts(authority, components=components),
            *graph_parts,
            *(
                preparation_frontier_part(
                    cursor,
                    index,
                    runtime_only=True,
                    dialect=components.dialect,
                    namespace="authority_cursor",
                    full_event=True,
                )
                for index, (cursor, _) in enumerate(additional)
            ),
        )
        acquired = closed_payload_rows(
            session,
            components,
            request.history,
            parts,
            cursor=cursors[0],
            maximum_rows=MAX_FACT_ROWS,
            previous_clock=None if known is None else known[3].value.clock,
            retain=not request.fresh_authority,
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
        authority_rows, graph_rows, evidence = [], [], []
        for row in rows:
            role = row["record_role"]
            if role.startswith("authority_cursor_"):
                evidence.append(row)
            elif role.startswith(("authority_", "identity_")):
                authority_rows.append(row)
            else:
                graph_rows.append(row)
        if additional:
            require_runtime_frontiers(additional, evidence, observation)
        facts = decode_runtime_authority_records(
            authority,
            authority_rows,
            (observation,) * len(authority.runtime_cursors),
            components=components,
            permission_store=session.permissions,
        )
        graph = graph_adapter.disclosure_graph(session, request, facts.identity, plan, graph_rows)
        if graph is NotImplemented:
            return NotImplemented
        if graph.routing is None and graph.profile is NotImplemented:
            raise TransactionScopeError("Current Context profile is unavailable.")
        result = ContextCurrentnessFacts(
            request,
            facts,
            graph.ownership,
            graph.conversation,
            graph.creation,
            graph.owner_facts(),
        )
        remember(session, request, result, clock)
        return detached(result)
