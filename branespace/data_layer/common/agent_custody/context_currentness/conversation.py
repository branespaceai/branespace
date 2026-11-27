"""Acquire the exact conversation, claim, preset and private owner on one native cut."""

from branespace.data_layer.common.agent_custody.context_currentness import sources as source_reader
from branespace.data_layer.common.transactions.admission import (
    read_history_pin,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.canonical_commands import current_message_content
from branespace.data_layer.common.transactions.fact_readers import (
    closed_components,
    closed_fact_session,
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import (
    owned_storage_phase,
    read_observed_record,
    require_observation,
)
from branespace.data_layer.common.transactions.query_parts import admitted_records, statement
from branespace.kernel.domain.model_context.compaction import ContextSourceSpan
from branespace.kernel.domain.substrate.objects import ObjectId, verified_structured_content
from branespace.kernel.ports.models.currentness import (
    ConversationContextFacts,
    ConversationContextRead,
    ConversationContextReadFacts,
    ConversationSourceReadFacts,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def current_conversation(session, request, *, adapter):
    session.require_coherent_read()
    phase = owned_storage_phase(session.transactions, session.transactions._scope)
    if (
        phase is None
        or phase.session is not session
        or type(request) is not ConversationContextRead
        or phase.observation.history != request.history
    ):
        return NotImplemented
    components = installed_fact_components(adapter.dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    selection = adapter.disclosure_parts(session, request, current_phase=phase)
    if selection is NotImplemented:
        return NotImplemented

    def acquire():
        parts, plan = selection
        sql, values = statement(
            (components.identity_parts(), *parts),
            dialect=adapter.dialect,
            maximum_rows=plan[0] + 16,
            independent_owners=True,
        )
        records = components.read(session._connection, sql, values)
        return decode_conversation(session, request, components, adapter, plan, records)

    return observe_conversation(session, request, acquire)


def observe_conversation(session, request, acquire):
    if session.transactions._scope is not None and not fixed_writer_reads_excluded(session):
        return acquire()
    return read_observed_record(
        session.personal_turns,
        participant="personal_turns",
        key=("context_conversation", request),
        read=acquire,
    )


def decode_conversation(session, request, components, adapter, plan, records):
    identity_rows, graph_rows = [], []
    for row in records:
        (identity_rows if row["record_role"].startswith("identity_") else graph_rows).append(row)
    identity = components.identity_decode(tuple(identity_rows))
    if identity is None or (identity.principal_id, identity.private_space_id) != (
        request.principal.principal_id,
        request.principal.private_space_id,
    ):
        return NotImplemented
    graph = adapter.disclosure_graph(session, request, identity, plan, graph_rows)
    if (
        graph is NotImplemented
        or graph.ownership is None
        or graph.conversation is None
        or graph.creation is None
        or graph.profile is NotImplemented
    ):
        return NotImplemented
    return ConversationContextReadFacts(
        request,
        identity,
        graph.ownership,
        graph.conversation,
        graph.creation,
        ConversationContextFacts(graph.turn, graph.profile, graph.function_turn),
    )


def read_conversation_sources(provider, request, sources, *, adapter):
    """Acquire bounded source bytes and their canonical membership on the owner's read cut."""
    if (
        type(request) is not ConversationContextRead
        or type(sources) is not tuple
        or any(type(source) is not ContextSourceSpan for source in sources)
    ):
        raise ValueError("Invalid conversation source selectors.")
    if (
        not 1 <= len(sources) <= 512
        or request.history.transition_event_id is not None
        or any(
            max(len(s.source_id.encode()), len(s.source_revision.encode())) > 4000 for s in sources
        )
    ):
        return NotImplemented
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    dialect = adapter.dialect
    components = closed_components(provider, dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        if (
            source_reader._read is not source_reader._READ
            or not adapter.source_readers
            or not native_readers_match(
                (session.branes, session.events, session.relations),
                adapter.source_readers,
                session._connection,
            )
            or not current_message_content(session, session.structured_content, dialect=dialect)
        ):
            return NotImplemented
        selection = adapter.disclosure_parts(session, request)
        if selection is NotImplemented:
            return NotImplemented
        graph_parts, plan = selection
        ctes, query, names, parameters = source_reader.source_graph_query(
            sources, dialect, include_bodies=True
        )
        materialized = "MATERIALIZED " if dialect == "sqlite" else ""
        ctes.append("source_material AS " + materialized + "(" + query + ")")
        source_part = (
            ctes,
            [
                "SELECT 'source_material' AS record_role,source_id AS record_key,"
                "selector_index AS record_position FROM rel_set_sources"
            ],
            ["sm." + key + " AS material_" + key for key in names],
            [
                "LEFT JOIN source_material sm ON k.record_role='source_material' "
                "AND sm.selector_index=k.record_position"
            ],
            parameters,
        )
        records = admitted_records(
            components,
            read=lambda sql, values: components.read(session._connection, sql, values),
            history=history,
            parts=(components.identity_parts(), *graph_parts, source_part),
            maximum_rows=4096,
            independent_owners=True,
        )
        storage, owner, material = [], [], []
        for row in records:
            role = row["record_role"]
            if role.startswith("storage_"):
                storage.append(row)
            elif role == "source_material":
                material.append(row)
            else:
                owner.append(row)
        observation = components.storage_decode(
            tuple(storage),
            expected_identity=history.identity,
            expected_revision=session._expected_revision,
            expected_history=history,
            cursor=None,
        )
        require_observation(
            observation,
            identity=history.identity,
            revision=session._expected_revision,
            history=history,
        )
        require_physical_schema(session._connection, observation)
        current = decode_conversation(session, request, components, adapter, plan, owner)
        if current is NotImplemented:
            return NotImplemented
        material.sort(key=lambda row: row["record_position"])
        if len(material) != len(sources):
            raise TransactionScopeError("Conversation sources differ from their request.")
        rows, contents = [], []
        for index, (source, row) in enumerate(zip(sources, material, strict=True)):
            if (
                row["record_key"] != source.source_id
                or row["record_position"] != index
                or row["material_selector_index"] != index
            ):
                raise TransactionScopeError("Conversation source selectors differ.")
            if (
                row["material_body_id"] != source.source_revision
                or row["material_body_text"] is None
            ):
                return NotImplemented
            contents.append(
                verified_structured_content(
                    ObjectId(source.source_revision),
                    row["material_body_size"],
                    row["material_body_text"],
                )
            )
            rows.append({name: row["material_" + name] for name in names})
        graphs = source_reader.decode_source_graphs(rows, sources, dialect)
        return ConversationSourceReadFacts(current, graphs, tuple(contents))
