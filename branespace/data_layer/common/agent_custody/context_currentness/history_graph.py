"""Bounded counts of exact two-member history projections in one native statement."""

from functools import lru_cache

from branespace.data_layer.common.agent_custody.graph_sets.read import _anchor, _equal, _rows
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import selector_table
from branespace.data_layer.common.agent_custody.graph_sets.selections import _table
from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _normal_text(column, dialect):
    # ASCII graphic endpoints suffice for the ordinary decoder's nonempty,
    # unpadded text rule. Everything outside this subset goes to that decoder.
    if dialect in ("sqlite", "oracle"):
        code = "unicode" if dialect == "sqlite" else "ASCII"
        ends = [f"{code}(substr({column},{offset},1))" for offset in (1, -1)]
    else:
        code = "UNICODE" if dialect == "sqlserver" else "ASCII"
        ends = [f"{code}(NULLIF({side}({column},1),''))" for side in ("LEFT", "RIGHT")]
    conditions = [value + " BETWEEN 33 AND 126" for value in ends]
    if dialect == "sqlite":
        conditions.extend((f"typeof({column})='text'", f"instr({column},char(0))=0"))
    return " AND ".join(conditions)


@lru_cache(maxsize=5)
def _counts_query(dialect):
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    branes, relations, members = (
        _table(dialect, name) for name in ("branes", "relations", "relation_participants")
    )
    member_fields = ("role", "target_type", "target_id")
    exact = [
        _equal(f"p{index}.{field}", f"s.p{index}_{field}", dialect)
        for index in (1, 2)
        for field in member_fields
    ]
    size_query = f"SELECT COUNT(*) FROM {members} all_p WHERE all_p.relation_id=r.id"
    size_join = ""
    size_predicate = f"({size_query})=2"
    if dialect == "sqlserver":
        # SQL Server disallows a subquery inside the aggregated CASE. Keep the
        # same indexed per-relation count as a column of the input row instead.
        size_join = f" CROSS APPLY ({size_query}) member_size(n)"
        size_predicate = "member_size.n=2"
    exact.extend(
        (
            _normal_text("r.id", dialect),
            _normal_text("r.source_event_id", dialect),
            _normal_text("r.created_at", dialect),
            "r.weight=1",
            "r.schema_version=1",
            size_predicate,
        )
    )
    if dialect == "sqlite":
        exact.extend(
            ("typeof(r.schema_version)='integer'", "typeof(r.weight) IN ('real','integer')")
        )
    hint = "/*+ LEADING(s a r) USE_NL(a r p1 p2) */ " if dialect == "oracle" else ""
    return (
        "history_hits AS (SELECT " + hint + "s.selector_index,COUNT(*) AS hit_count,"
        "SUM(CASE WHEN " + " AND ".join(exact) + " THEN 1 ELSE 0 END) AS exact_count "
        "FROM rel_set_history_edges s "
        + join
        + " "
        + members
        + " a ON "
        + _equal("a.target_type", "s.target_type", dialect)
        + " AND "
        + _equal("a.target_id", "s.target_id", dialect)
        + " "
        + join
        + " "
        + relations
        + " r ON r.id=a.relation_id AND "
        + _equal("r.relation_type", "s.relation_type", dialect)
        + f" LEFT JOIN {members} p1 ON p1.relation_id=r.id AND p1.position=1"
        + f" LEFT JOIN {members} p2 ON p2.relation_id=r.id AND p2.position=2"
        + size_join
        + " GROUP BY s.selector_index)",
        "SELECT (SELECT COUNT(*) FROM rel_set_history_branes s "
        + join
        + " "
        + branes
        + " b ON "
        + _equal("b.id", "s.identity_id", dialect)
        + " WHERE "
        + _equal("b.brane_type", "s.brane_kind", dialect)
        + " AND "
        + _normal_text("b.source_event_id", dialect)
        + " AND "
        + _normal_text("b.created_at", dialect)
        + ") AS brane_count,(SELECT COUNT(*) FROM rel_set_history_edges s LEFT JOIN history_hits h "
        "ON h.selector_index=s.selector_index WHERE COALESCE(h.hit_count,0)=s.match_count "
        "AND COALESCE(h.exact_count,0)=s.match_count) AS graph_count"
        + (" FROM dual" if dialect == "oracle" else ""),
    )


def history_graph_counts(session, required, selectors, expected, *, adapter):
    """Count only positive exact facts. An uncommon shape uses full ordinary reads.

    A match selector normally returns the earliest exact match. Two competing
    candidates go to that reader, which retains its ordering and diagnostics.
    No currentness or read permission is derived from these counts.
    """
    owners = session.branes, session.events, session.relations
    if (
        not adapter.source_readers
        or not native_readers_match(owners, adapter.source_readers, session._connection)
        or any(
            getattr(module, name) is not original for module, name, original in adapter.functions
        )
    ):
        return None
    session.require_coherent_read()
    from branespace.data_layer.common.agent_custody.context_journal.answer_history import (
        observed_graph_counts,
    )

    rows = observed_graph_counts(session, required, selectors, expected)
    if rows is None:
        query = history_count_statement(required, selectors, expected, adapter.dialect)
        if query is None:
            return None
        ctes, counts, parameters = query
        rows = _rows(
            session._connection,
            "WITH " + ",".join(ctes) + " " + counts,
            parameters,
            adapter.dialect,
        )
    if len(rows) != 1 or any(
        type(rows[0][key]) is not int for key in ("brane_count", "graph_count")
    ):
        raise TransactionScopeError("Bounded history graph counts are malformed.")
    if rows[0]["brane_count"] == len(required):
        from branespace.data_layer.common.agent_custody.graph_sets.read import remember_target_types

        remember_target_types(session, required)
    return rows[0]["brane_count"], rows[0]["graph_count"]


def history_count_statement(required, selectors, expected, dialect):
    """Compose exact graph counts for the history reader or the answer's coherent acquisition."""
    if not 2 <= len(required) <= 8192 or not 1 <= len(selectors) == len(expected) <= 16384:
        return None
    # Both endpoints of the same unique edge can have independent windows.
    # Associate each with its complete already-validated participant tuple.
    keys = []
    for selector in selectors:
        if type(selector) is RelationMatch:
            anchor = _anchor(selector)
            keys.append((selector.relation_type, anchor.target_type.value, anchor.target_id))
        elif type(selector) is RelationTargetWindow and len(selector.relation_types) == 1:
            keys.append((selector.relation_types[0], selector.target_type, selector.target_id))
        else:
            return None
    anchors = set(keys)
    patterns = {}
    for selector, key, (_, _, participants) in zip(selectors, keys, expected, strict=True):
        if type(selector) is RelationMatch:
            participants = selector.participants
        if participants is None:
            continue
        if len(participants) != 2 or tuple(p.position for p in participants) != (1, 2):
            return None
        targets = tuple((p.target_type.value, p.target_id) for p in participants)
        if targets[0] == targets[1]:
            return None
        for target in targets:
            lookup = key[0], *target
            if lookup in anchors and patterns.setdefault(lookup, participants) != participants:
                return None
    edges = []
    for index, (key, (count, _, _)) in enumerate(zip(keys, expected, strict=True)):
        pair = patterns.get(key)
        if count not in (0, 1) or count == 1 and pair is None:
            return None
        fields = (
            (None,) * 6
            if pair is None
            else tuple(v for p in pair for v in (p.role, p.target_type.value, p.target_id))
        )
        edges.append((index, count, *key, *fields))
    if any(
        len(value.encode("utf-8")) > 4000
        for record in (*required, *edges)
        for value in record
        if type(value) is str
    ):
        return None
    branes, first = selector_table(
        "history_branes", required, ("identity_id", "brane_kind"), dialect=dialect
    )
    fields = (
        "selector_index",
        "match_count",
        "relation_type",
        "target_type",
        "target_id",
        "p1_role",
        "p1_target_type",
        "p1_target_id",
        "p2_role",
        "p2_target_type",
        "p2_target_id",
    )
    relations, second = selector_table("history_edges", edges, fields, dialect=dialect)
    hits, counts = _counts_query(dialect)
    return (branes, relations, hits), counts, first | second
