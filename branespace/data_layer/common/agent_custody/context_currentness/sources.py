"""One native source-graph set for model rendering and publication validation."""

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.read import relation_selection_parts
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import (
    event_decoder,
    packed_array,
    packed_rows,
    selector_table,
    unpack,
)
from branespace.data_layer.common.transactions.observations import detached, native_readers_match
from branespace.kernel.domain.model_context.compaction import ContextSourceSpan
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.ports.models.currentness import ContextMessageGraphFacts
from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
_RELATION = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANT = ("role", "target_type", "target_id", "position")
_READ = _read


def read_source_graphs(session, sources, *, conversation_id, adapter):
    session.require_coherent_read()
    owners = (session.branes, session.events, session.relations)
    if not adapter.source_readers or not native_readers_match(
        owners, adapter.source_readers, session._connection
    ):
        return NotImplemented
    if type(sources) is not tuple or any(
        type(source) is not ContextSourceSpan for source in sources
    ):
        raise ValueError("Context sources require an exact set of spans.")
    if not sources:
        return ()
    if any(
        len(value.encode("utf-8")) > 4000
        for source in sources
        for value in (source.source_id, source.source_revision, conversation_id)
    ):
        return NotImplemented
    dialect = adapter.dialect
    observed = getattr(session, "_prompt_observations", None)
    if observed is not None:
        # Eligibility precedes lookup: a substituted native reader must take
        # its ordinary path even when this prompt has already read the graph.
        # Only canonical graph rows are retained, never the owner's permission
        # decision or message bytes. Source/content validation remains outside.
        facts = observed.read_in_session(
            session,
            (
                "context.message_graphs",
                dialect,
                conversation_id,
                tuple(
                    (source.source_id, source.source_revision, source.start, source.end)
                    for source in sources
                ),
            ),
            lambda: _read_source_graphs(session, sources, dialect=dialect),
            dependency="history",
            retain=lambda _: len(sources) <= 4096,
        )
        return detached(facts)
    return _read_source_graphs(session, sources, dialect=dialect)


def read_source_material(session, sources, *, conversation_id, adapter, graph_reader):
    """Return the exact message graphs and verified bodies on this admitted read cut."""
    from branespace.data_layer.common.transactions.canonical_commands import current_message_content
    from branespace.kernel.domain.substrate.objects import ObjectId, verified_structured_content

    session.require_coherent_read()
    if (
        type(sources) is not tuple
        or not 1 <= len(sources) <= 512
        or type(conversation_id) is not str
        or len(conversation_id.encode()) > 4000
        or any(
            type(span) is not ContextSourceSpan
            or max(len(span.source_id.encode()), len(span.source_revision.encode())) > 4000
            for span in sources
        )
        or getattr(session.context_message_graphs, "__func__", None) is not graph_reader
        or _read is not _READ
        or not adapter.source_readers
        or not native_readers_match(
            (session.branes, session.events, session.relations),
            adapter.source_readers,
            session._connection,
        )
        or not current_message_content(session, session.structured_content, dialect=adapter.dialect)
    ):
        return NotImplemented
    ctes, selected, _, parameters = source_graph_query(
        sources, adapter.dialect, include_bodies=True
    )
    query = "WITH " + ",".join(ctes) + " " + selected + " ORDER BY i.selector_index"
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = session.transactions._storage_phase
    acquisition = getattr(phase, "_context_publication", None)
    current_writer = (
        type(phase) is StorageObservationPhase
        and phase.session is session
        and phase.scope is not None
        and acquisition is not None
        and fixed_writer_reads_excluded(session)
    )
    cut = phase.read_checkpoint(phase.scope) if current_writer else None
    records = _read(
        session._connection, query, parameters, dialect=adapter.dialect, bound=len(sources)
    )
    graphs = decode_source_graphs(records, sources, adapter.dialect)
    if any(graph.message is None or graph.message.brane_type != "core.message" for graph in graphs):
        return graphs, None
    if any(
        row["body_id"] != source.source_revision or row["body_text"] is None
        for row, source in zip(records, sources, strict=True)
    ):
        return graphs, None
    bodies = tuple(
        verified_structured_content(
            ObjectId(source.source_revision), row["body_size"], row["body_text"]
        )
        for row, source in zip(records, sources, strict=True)
    )
    if current_writer:
        phase.require_read_unchanged(phase.scope, cut)
        known = getattr(phase, "_publication_source_rows", None)
        targets = {graph.message.id for graph in graphs}
        if known is not None and known[0] is acquisition and known[1] == cut:
            targets.update(known[2])
        if len(targets) <= 4096:
            phase._publication_source_rows = acquisition, cut, frozenset(targets)
    return graphs, bodies


def source_graph_query(sources, dialect, *, include_bodies=False):
    selectors = []
    for source in sources:
        selectors.extend(
            (
                RelationTargetWindow(
                    "brane", source.source_id, ("core.conversation.has_message",), 2
                ),
                RelationMatch(
                    "core.message.has_content_object",
                    (
                        RelationParticipant("message", "brane", source.source_id, 1),
                        RelationParticipant("content", "object", source.source_revision, 2),
                    ),
                ),
            )
        )
    ctes, parameters = relation_selection_parts(tuple(selectors), dialect)
    if dialect == "sqlite":
        # The per-source packing must consume the set once; flattening its
        # window into each correlated aggregate repeats the entire graph join.
        ctes = [
            sql.replace("rel_set_selected AS (", "rel_set_selected AS MATERIALIZED (")
            for sql in ctes
        ]
    # Group the two selectors by source once. An equality join on this keyed
    # rowset avoids rescanning all selected relations for every message.
    materialized = "MATERIALIZED " if dialect == "sqlite" else ""
    ctes.append(
        "source_links AS " + materialized + "(SELECT s.*,"
        "FLOOR(s.selector_index/2.0) AS source_index FROM rel_set_selected s)"
    )
    selected = [(i, source.source_id, source.source_revision) for i, source in enumerate(sources)]
    source_cte, source_parameters = selector_table(
        "sources",
        selected if include_bodies else [item[:2] for item in selected],
        ("selector_index", "source_id", "object_id")
        if include_bodies
        else ("selector_index", "source_id"),
        dialect=dialect,
    )
    ctes.append(source_cte)
    parameters.update(source_parameters)
    members = packed_rows(
        tuple((name, "p." + name) for name in _PARTICIPANT),
        "relation_participants p",
        "p.relation_id=r.id",
        dialect=dialect,
    )
    graph_fields = (
        [(name, "r." + name) for name in _RELATION]
        + [("event_" + name, "e." + name) for name in _EVENT]
        + [
            ("selector_index", "s.selector_index"),
            ("ordinal", "s.ordinal"),
            ("participant_rows", members),
        ]
    )
    graph_source = (
        "source_links s "
        + ("CROSS JOIN" if dialect == "sqlite" else "JOIN")
        + " relations r ON r.id=s.id LEFT JOIN events e ON e.id=r.source_event_id"
    )
    graph_join = ""
    if dialect in ("sqlite", "oracle"):
        # Pack the entire selected graph set once, keyed by source. A scalar
        # subquery per message let Oracle re-expand the complete selector join
        # for every source; SQLite also repeated its per-source aggregate.
        # Join the message type here to keep malformed/non-message behavior
        # identical. Missing relations remain an empty set in the decoder.
        ctes.append(
            "source_graphs AS "
            + materialized
            + "(SELECT s.source_index,"
            + packed_array(tuple(graph_fields), dialect=dialect)
            + " AS source_relations FROM "
            + graph_source
            + " JOIN rel_set_sources selected_source ON selected_source.selector_index=s.source_index"
            + " JOIN branes selected_message ON selected_message.id=selected_source.source_id"
            + " AND selected_message.brane_type='core.message' GROUP BY s.source_index)"
        )
        graphs = "g.source_relations"
        graph_join = " LEFT JOIN source_graphs g ON g.source_index=i.selector_index"
    else:
        graphs = packed_rows(
            tuple(graph_fields),
            graph_source,
            "b.brane_type='core.message' AND s.source_index=i.selector_index",
            dialect=dialect,
        )
    fields = [
        ("selector_index", "i.selector_index"),
        *(("message_" + name, "b." + name) for name in _BRANE),
        *(("creation_" + name, "e." + name) for name in _EVENT),
        ("source_relations", graphs),
    ]
    joins = (
        " FROM rel_set_sources i "
        "LEFT JOIN branes b ON b.id=i.source_id "
        "LEFT JOIN events e ON e.id=b.source_event_id AND b.brane_type='core.message'" + graph_join
    )
    if include_bodies:
        from branespace.data_layer.common.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
        from branespace.kernel.domain.substrate.objects import MAX_CONTENT_BATCH_ITEM_BYTES

        native = _Native(dialect)
        joins += (
            " LEFT JOIN structured_content_references ref ON ref.brane_id=b.id "
            "AND ref.object_id=i.object_id AND b.brane_type='core.message'"
            f" AND ref.schema_id={native.bind('source_body_schema')} LEFT JOIN structured_content_objects obj"
            " ON obj.object_id=ref.object_id"
        )
        parameters["source_body_schema"] = MESSAGE_CONTENT_SCHEMA_ID
        length = {
            "sqlite": "length(CAST(obj.payload_text AS BLOB))",
            "postgresql": "octet_length(obj.payload_text)",
            "mysql": "OCTET_LENGTH(obj.payload_text)",
            "sqlserver": "DATALENGTH(obj.payload_text)",
            "oracle": "DBMS_LOB.GETLENGTH(obj.payload_text)",
        }[dialect]
        maximum = MAX_CONTENT_BATCH_ITEM_BYTES
        physical = maximum * (2 if dialect == "sqlserver" else 1)
        size = f"CASE WHEN {length} BETWEEN 0 AND {physical} THEN {length} ELSE {physical + 1} END"
        total_limit = 8 * 1024 * 1024 // (4 if dialect == "oracle" else 1)
        fields.extend(
            (
                ("body_id", "obj.object_id"),
                ("body_size", "obj.size_bytes"),
                (
                    "body_text",
                    f"CASE WHEN obj.size_bytes BETWEEN 0 AND {maximum} "
                    f"AND {length}<={physical} AND SUM({size}) OVER ()<={total_limit} "
                    "THEN obj.payload_text END",
                ),
            )
        )
    query = "SELECT " + ",".join(expr + " AS " + key for key, expr in fields) + joins
    return ctes, query, tuple(key for key, _ in fields), parameters


def _read_source_graphs(session, sources, *, dialect):
    ctes, selected, _, parameters = source_graph_query(sources, dialect)
    query = "WITH " + ",".join(ctes) + " " + selected + " ORDER BY i.selector_index"
    records = _read(session._connection, query, parameters, dialect=dialect, bound=len(sources))
    return decode_source_graphs(records, sources, dialect)


def decode_source_graphs(records, sources, dialect):
    if len(records) != len(sources):
        raise TransactionScopeError("Context source set differs from its selectors.")
    result, events, relations = [], {}, {}

    def event(row, prefix):
        if row[prefix + "id"] is None:
            return None
        values = tuple(row[prefix + name] for name in _EVENT)
        if values not in events:
            events[values] = event_decoder(dialect)(dict(zip(_EVENT, values, strict=True)))
        return events[values]

    for index, row in enumerate(records):
        if row["selector_index"] != index:
            raise TransactionScopeError("Context source set order is invalid.")
        message = (
            None
            if row["message_id"] is None
            else Brane(**{name: row["message_" + name] for name in _BRANE})
        )
        groups = ({}, {})
        for graph in unpack(row["source_relations"]):
            selector, ordinal = graph["selector_index"] - 2 * index, graph["ordinal"]
            if (
                type(selector) is not int
                or selector not in (0, 1)
                or type(ordinal) is not int
                or ordinal < 1
                or ordinal in groups[selector]
            ):
                raise TransactionScopeError("Context source relation order is invalid.")
            members = sorted(unpack(graph["participant_rows"]), key=lambda item: item["position"])
            key = tuple(graph[name] for name in _RELATION) + tuple(
                tuple(item[name] for name in _PARTICIPANT) for item in members
            )
            if key not in relations:
                relations[key] = Relation(
                    **{name: graph[name] for name in _RELATION},
                    participants=tuple(RelationParticipant(**item) for item in members),
                )
            groups[selector][ordinal] = relations[key], event(graph, "event_")
        for group in groups:
            if sorted(group) != list(range(1, len(group) + 1)):
                raise TransactionScopeError("Context source relation window is incomplete.")
        result.append(
            ContextMessageGraphFacts(
                message,
                event(row, "creation_"),
                *(tuple(group[key] for key in sorted(group)) for group in groups),
            )
        )
    return tuple(result)
