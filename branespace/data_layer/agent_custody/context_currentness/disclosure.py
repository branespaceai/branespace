"""Acquire a local model disclosure and the Context evidence for that same exit."""

from dataclasses import replace

from branespace.data_layer.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.transactions.fact_readers import (
    _closed_grant_admission,
    decode_runtime_authority_records,
    runtime_authority_inputs,
    runtime_authority_payload_parts,
)
from branespace.data_layer.transactions.observations import detached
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


def read_authority_and_context(session, authority, context, components, graph_adapter, *, phase=None):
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
    if phase is not None and graph.routing is None and graph.ownership is not None and graph.creation is not None:
        from branespace.data_layer.agent_custody.context_currentness.conversation import (
            observe_conversation,
        )
        from branespace.data_layer.agent_custody.turns.private_owner import owned_resource_key
        from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
        from branespace.data_layer.transactions.phase import read_observed_record
        from branespace.kernel.ports.models.currentness import (
            ConversationContextRead,
            ConversationContextReadFacts,
        )

        if phase.scope is None or fixed_writer_reads_excluded(session):
            phase.require_read_unchanged(phase.scope, checkpoint)
            view = ConversationContextRead(context.history, context.principal, context.owner)
            projection = ConversationContextReadFacts(
                view, facts.identity, graph.ownership, graph.conversation, graph.creation,
                ConversationContextFacts(graph.turn, graph.profile, graph.function_turn),
            )
            observe_conversation(session, view, lambda: projection)
            owner = session.ownership
            read_observed_record(owner, participant="ownership",
                key=owned_resource_key(owner, context.conversation_id, context.principal),
                read=lambda: (graph.ownership, graph.conversation))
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
