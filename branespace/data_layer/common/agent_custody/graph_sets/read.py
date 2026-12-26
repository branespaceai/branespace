"""Set forms of existing relation reads within the caller's native custody.

Only selector batches are bounded. Every selected relation keeps its complete
participant rows and the original decoder, including malformed-row failures.
"""

import json
import re
from contextlib import closing
from importlib import import_module

from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.ports.substrate.relations import (
    RelationMatch,
    RelationReadError,
    RelationReadResult,
    RelationTargetWindow,
)

from .rowsets import packed_array, packed_rows, selector_table, unpack

_CHUNK_SIZE = 64
_BIND_LIMIT = 900
_FIELDS = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANTS = ("role", "target_type", "target_id", "position")


def _anchor(selector):
    # A content-addressed object or provider can be shared by an entire home.
    # Prefer the last brane participant (e.g. this message/turn) as the indexed
    # candidate key. All participants, cardinality and ordering still validate.
    return next(
        (p for p in reversed(selector.participants) if p.target_type.value == "brane"),
        selector.participants[-1],
    )


def _equal(field, parameter, dialect):
    comparison = field + "=" + parameter
    if dialect == "sqlserver":
        # SQL Server pads strings for equality even under a binary collation.
        comparison += f" AND DATALENGTH({field})=DATALENGTH({parameter})"
    return "(" + comparison + ")"


def _rows(connection, sql, parameters, dialect):
    if dialect in ("mysql", "oracle", "sqlserver"):
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        options = (
            {}
            if dialect != "oracle"
            else {
                "clob_parameters": tuple(
                    name
                    for name, value in parameters.items()
                    if type(value) is str and len(value.encode("utf-8")) > 4000
                )
            }
        )
        return native.rows(connection, sql, parameters, **options)
    cursor = connection.execute(sql, parameters)
    try:
        return cursor.fetchall()
    finally:
        cursor.close()


def remember_target_types(session, items):
    """Keep only the IDs and types that this writer actually selected from branes."""
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(session.transactions, "_storage_phase", None)
    if (
        type(phase) is StorageObservationPhase
        and phase.session is session
        and phase.scope is not None
        and fixed_writer_reads_excluded(session)
    ):
        records = phase_record_observations(phase)
        if records is not None:
            values = {("branes", ("existing_type", identity)): kind for identity, kind in items}
            records.read_many(tuple(values), lambda keys: tuple(values[k] for k in keys))


def graph_target_types(store, keys, phase):
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    def acquire(missing):
        values = []
        for offset in range(0, len(missing), 100):
            requested = tuple(key[1][1] for key in missing[offset : offset + 100])
            for identity, row in zip(requested, store.get_branes(requested), strict=True):
                if row is None or row.id != identity:
                    raise BraneValidationError(f"brane not found: {identity}.")
                values.append(row.brane_type)
        return tuple(values)

    records = (
        phase_record_observations(phase)
        if type(phase) is StorageObservationPhase and phase.session.branes is store
        else None
    )
    selectors = tuple(("branes", ("existing_type", key)) for key in keys)
    kinds = acquire(selectors) if records is None else records.read_many(selectors, acquire)
    return dict(zip(keys, kinds, strict=True))


def read_exact_branes(connection, identities, *, dialect, decode):
    """A bounded set of primary-key probes, preserving caller order and holes."""
    from branespace.kernel.domain.substrate.branes import require_non_empty

    if type(identities) is not tuple or any(type(value) is not str for value in identities):
        raise BraneValidationError("Brane set selectors are invalid.")
    for value in identities:
        require_non_empty("brane_id", value)
    found = {}
    unique = tuple(dict.fromkeys(identities))
    requested = set(unique)
    for row in _exact_rows(
        connection,
        unique,
        table="branes",
        fields=("id", "brane_type", "source_event_id", "created_at"),
        dialect=dialect,
    ):
        brane = decode(row)
        if brane.id not in requested or brane.id in found:
            raise BraneValidationError("Brane set differs from its selectors.")
        found[brane.id] = brane
    return tuple(found.get(identity) for identity in identities)


def relation_selection_parts(
    selectors, dialect, *, after=None, participant_count=None, unfiltered_types=False, compact=None
):
    """Original ordered point/window selection, without materializing its rows."""
    if len(selectors) > 1 and after is None and participant_count is None and not unfiltered_types:
        return _set_selection_parts(selectors, dialect, compact=compact)
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    parameters, ctes, selected = {}, [], []
    for index, selector in enumerate(selectors):
        prefix = f"rel_set_{index}_"

        def value(name, content, prefix=prefix):
            parameters[prefix + name] = content
            return bind(prefix + name)

        if type(selector) is RelationMatch:
            anchor = _anchor(selector)
            target_type, target_id = anchor.target_type.value, anchor.target_id
            predicates = [_equal("r.relation_type", value("kind", selector.relation_type), dialect)]
            predicates.append(
                "(SELECT COUNT(*) FROM relation_participants p "
                "WHERE p.relation_id=r.id)=" + value("count", len(selector.participants))
            )
            # Positions and total cardinality retain the exact original multiset,
            # including rejection of extra/misordered/competing participants.
            for position, participant in enumerate(selector.participants):
                predicates.append(
                    "EXISTS (SELECT 1 FROM relation_participants p "
                    "WHERE p.relation_id=r.id AND "
                    + " AND ".join(
                        (
                            _equal("p." + name, value(f"p{position}_{name}", content), dialect)
                            if name != "position"
                            else "p.position=" + value(f"p{position}_{name}", content)
                        )
                        for name, content in (
                            ("position", participant.position),
                            ("role", participant.role),
                            ("target_type", participant.target_type.value),
                            ("target_id", participant.target_id),
                        )
                    )
                    + ")"
                )
            limit = 1
        else:
            target_type, target_id = selector.target_type, selector.target_id
            predicates = [
                "("
                + " OR ".join(
                    _equal("r.relation_type", value(f"kind{position}", kind), dialect)
                    for position, kind in enumerate(selector.relation_types)
                )
                + ")"
                if selector.relation_types
                else ("1=1" if unfiltered_types else "1=0")
            ]
            limit = selector.limit
        ctes.append(
            f"rel_set_anchor_{index} AS (SELECT DISTINCT relation_id "
            "FROM relation_participants p WHERE "
            + _equal("p.target_type", value("anchor_type", target_type), dialect)
            + " AND "
            + _equal("p.target_id", value("anchor_id", target_id), dialect)
            + ")"
        )
        if after is not None:
            created, identity = value("after_created", after[0]), value("after_id", after[1])
            predicates.append(
                f"(r.created_at>{created} OR (r.created_at={created} AND r.id>{identity}))"
            )
        if participant_count is not None:
            predicates.append(
                "(SELECT COUNT(*) FROM relation_participants p "
                "WHERE p.relation_id=r.id)=" + value("count", participant_count)
            )
        ctes.append(
            f"rel_set_{index} AS (SELECT r.id,ROW_NUMBER() OVER "
            f"(ORDER BY r.created_at,r.id) AS ordinal FROM rel_set_anchor_{index} a "
            "JOIN relations r ON r.id=a.relation_id WHERE " + " AND ".join(predicates) + ")"
        )
        selected.append(
            f"SELECT {index} AS selector_index,id,ordinal FROM rel_set_{index} "
            f"WHERE ordinal<={limit}"
        )
    ctes.append("rel_set_selected AS (" + " UNION ALL ".join(selected) + ")")
    return ctes, parameters


def _set_selection_parts(selectors, dialect, *, compact=None):
    """Drive one graph join from a bounded selector table.

    A separate graph and sort for every selector inflated statement planning to
    thousands of nodes. These rows carry the same exact predicates and each
    selector's own limit, including repeated selectors and complete participants.
    """
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    parameters = {}
    suffix = " FROM dual" if dialect == "oracle" else ""

    def value(content):
        name = f"rel_set_value_{len(parameters)}"
        parameters[name] = content
        return bind(name)

    requested_rows, expected_rows = [], []
    for index, selector in enumerate(selectors):
        if type(selector) is RelationMatch:
            anchor = _anchor(selector)
            target_type, target_id = anchor.target_type.value, anchor.target_id
            kinds, limit, count = (selector.relation_type,), 1, len(selector.participants)
            for participant in selector.participants:
                expected_rows.append(
                    (
                        index,
                        participant.position,
                        participant.role,
                        participant.target_type.value,
                        participant.target_id,
                    )
                )
        else:
            target_type, target_id = selector.target_type, selector.target_id
            kinds, limit, count = selector.relation_types, selector.limit, -1
        for kind in kinds:
            requested_rows.append((index, limit, count, kind, target_type, target_id))
    ctes = []
    if compact is None:
        compact = _compact_selectors(selectors)
    for name, rows, fields in (
        (
            "requested",
            requested_rows,
            (
                "selector_index",
                "maximum_rows",
                "match_count",
                "relation_type",
                "target_type",
                "target_id",
            ),
        ),
        (
            "expected",
            expected_rows,
            ("selector_index", "position", "role", "target_type", "target_id"),
        ),
    ):
        if not rows and name != "requested":
            continue
        if compact:
            table, bindings = selector_table(name, rows, fields, dialect=dialect)
            ctes.append(table)
            parameters.update(bindings)
        elif dialect == "sqlite":
            # Do not build native UNION SQL only to discard it for these two
            # inert rowsets. Their exact text/position predicates are unchanged.
            parameter = "rel_set_" + name + "_json"
            parameters[parameter] = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
            materialized = "MATERIALIZED " if name == "expected" else ""
            ctes.append(
                "rel_set_"
                + name
                + " AS "
                + materialized
                + "(SELECT "
                + ",".join(
                    f"json_extract(value,'$[{index}]') AS {field}"
                    for index, field in enumerate(fields)
                )
                + " FROM json_each(:"
                + parameter
                + "))"
            )
        else:
            ctes.append(
                "rel_set_"
                + name
                + " AS ("
                + " UNION ALL ".join(
                    "SELECT "
                    + ",".join(
                        (str(content) if type(content) is int else value(content)) + " AS " + field
                        for field, content in zip(fields, row, strict=True)
                    )
                    + suffix
                    for row in rows
                )
                + ")"
            )
    exact, indexed_exact = "", bool(expected_rows) and dialect == "oracle"
    if expected_rows and not indexed_exact:
        comparisons = " AND ".join(
            _equal("p." + name, "q." + name, dialect)
            for name in ("role", "target_type", "target_id")
        )
        exact = (
            " AND (s.match_count<0 OR ((SELECT COUNT(*) FROM relation_participants p "
            "WHERE p.relation_id=r.id)=s.match_count AND NOT EXISTS ("
            "SELECT 1 FROM rel_set_expected q WHERE q.selector_index=s.selector_index "
            "AND NOT EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id "
            "AND p.position=q.position AND " + comparisons + "))))"
        )
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    hint = (
        "/*+ LEADING(s a r) USE_NL(a r) INDEX(a (target_type target_id)) INDEX(r (id)) */ "
        if dialect == "oracle"
        else ""
    )
    ctes.append(
        "rel_set_candidates AS (SELECT "
        + hint
        + "DISTINCT s.selector_index,s.maximum_rows,r.id,r.created_at "
        + (",s.match_count " if indexed_exact else "")
        + "FROM rel_set_requested s "
        + join
        + " relation_participants a ON "
        + _equal("a.target_type", "s.target_type", dialect)
        + " AND "
        + _equal("a.target_id", "s.target_id", dialect)
        + " "
        + join
        + " relations r ON r.id=a.relation_id WHERE "
        + _equal("r.relation_type", "s.relation_type", dialect)
        + exact
        + ")"
    )
    selected = "rel_set_candidates"
    if indexed_exact:
        # The previous nested NOT EXISTS re-expanded JSON_TABLE(expected) for
        # every candidate. Join the expected set once and retain both halves
        # of exact matching: every expected participant and total cardinality.
        comparisons = " AND ".join(
            _equal("p." + name, "q." + name, dialect)
            for name in ("role", "target_type", "target_id")
        )
        ctes.append(
            "rel_set_exact AS (SELECT /*+ LEADING(c q p) USE_HASH(q) USE_NL(p) "
            "INDEX(p (relation_id position)) */ c.selector_index,c.maximum_rows,c.id,c.created_at "
            "FROM rel_set_candidates c LEFT JOIN rel_set_expected q "
            "ON q.selector_index=c.selector_index LEFT JOIN relation_participants p "
            "ON p.relation_id=c.id AND p.position=q.position AND "
            + comparisons
            + " GROUP BY c.selector_index,c.maximum_rows,c.id,c.created_at,c.match_count "
            "HAVING c.match_count<0 OR (COUNT(p.position)=c.match_count AND "
            "(SELECT COUNT(*) FROM relation_participants all_p WHERE all_p.relation_id=c.id)"
            "=c.match_count))"
        )
        selected = "rel_set_exact"
    ctes.append(
        "rel_set_ranked AS (SELECT selector_index,id,maximum_rows,ROW_NUMBER() OVER "
        "(PARTITION BY selector_index ORDER BY created_at,id) AS ordinal FROM " + selected + ")"
    )
    ctes.append(
        "rel_set_selected AS (SELECT selector_index,id,ordinal FROM rel_set_ranked "
        "WHERE ordinal<=maximum_rows)"
    )
    return ctes, parameters


def _query(
    selectors, dialect, *, after=None, participant_count=None, unfiltered_types=False, compact=None
):
    ctes, parameters = relation_selection_parts(
        selectors,
        dialect,
        after=after,
        participant_count=participant_count,
        unfiltered_types=unfiltered_types,
        compact=compact,
    )
    if len(selectors) > 1 and after is None and participant_count is None and not unfiltered_types:
        participants = packed_rows(
            tuple((name, "p." + name) for name in _PARTICIPANTS),
            "relation_participants p",
            "p.relation_id=r.id",
            dialect=dialect,
        )
        if dialect in ("sqlite", "oracle"):
            # Aggregate ordinal references once, then probe only selected IDs.
            # A correlated scalar may re-expand the graph for every relation.
            references = packed_array(
                (("selector_index", "x.selector_index"), ("ordinal", "x.ordinal")), dialect=dialect
            )
            ctes.append(
                "rel_set_references AS (SELECT x.id,"
                + references
                + " AS selector_refs FROM rel_set_selected x GROUP BY x.id)"
            )
            hint = "/*+ LEADING(s r) USE_NL(r) INDEX(r (id)) */ " if dialect == "oracle" else ""
            join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
            return (
                "WITH "
                + ",".join(ctes)
                + " SELECT "
                + hint
                + ",".join("r." + field for field in _FIELDS)
                + ",s.selector_refs,"
                + participants
                + " AS participant_rows "
                + "FROM rel_set_references s "
                + join
                + " relations r ON r.id=s.id"
            ), parameters
        references = packed_rows(
            (("selector_index", "x.selector_index"), ("ordinal", "x.ordinal")),
            "rel_set_selected x",
            "x.id=r.id",
            dialect=dialect,
        )
        sql = (
            "WITH "
            + ",".join(ctes)
            + " SELECT "
            + ",".join("r." + field for field in _FIELDS)
            + ","
            + references
            + " AS selector_refs,"
            + participants
            + " AS participant_rows "
            "FROM (SELECT DISTINCT id FROM rel_set_selected) s JOIN relations r ON r.id=s.id"
        )
        return sql, parameters
    hint = (
        "/*+ LEADING(s r p) USE_NL(r p) INDEX(r (id)) INDEX(p (relation_id)) */ "
        if dialect == "oracle"
        else ""
    )
    sql = (
        "WITH "
        + ",".join(ctes)
        + " SELECT "
        + hint
        + "s.selector_index,s.ordinal,"
        + ",".join("r." + field for field in _FIELDS)
        + ","
        + ",".join("p." + field for field in _PARTICIPANTS)
        + " FROM rel_set_selected s JOIN relations r ON r.id=s.id "
        "LEFT JOIN relation_participants p ON p.relation_id=r.id "
        "ORDER BY s.selector_index,s.ordinal,p.position"
    )
    return sql, parameters


def _binding_count(sql, dialect):
    pattern = r":[a-z][a-z0-9_]*" if dialect in ("sqlite", "oracle") else r"%\([a-z][a-z0-9_]*\)s"
    return len(re.findall(pattern, sql))


def _compact_selectors(selectors):
    # Preserve the original unbounded text semantics: never truncate a selector
    # to a native JSON_TABLE scalar width. Exceptional wide values keep binds.
    for selector in selectors:
        values = (
            (
                selector.relation_type,
                *(
                    value
                    for p in selector.participants
                    for value in (p.role, p.target_type.value, p.target_id)
                ),
            )
            if type(selector) is RelationMatch
            else (selector.target_type, selector.target_id, *selector.relation_types)
        )
        if any(len(value.encode("utf-8")) > 4000 for value in values):
            return False
    return True


def _batches(selectors, dialect):
    if len(selectors) > 1 and _compact_selectors(selectors):
        yield selectors, False, True
        return
    batch, count = [], 0
    text_bindings = 2 if dialect == "sqlserver" else 1
    for selector in selectors:
        # Bound both representations without compiling a full statement for
        # every selector. Native set windows repeat their anchor per type;
        # SQL Server point predicates repeat text binds for DATALENGTH.
        if type(selector) is RelationMatch:
            participants = len(selector.participants)
            required = 1 + participants + text_bindings * (3 + 3 * participants)
        else:
            kinds = len(selector.relation_types)
            required = max(text_bindings * (kinds + 2), 3 * kinds)
        # SQLite's set form binds two JSON rowsets, regardless of selector
        # count. Its point-form parameter count only matters for an oversized
        # single selector; splitting ordinary sets by that count wastes reads.
        if batch and (
            len(batch) == _CHUNK_SIZE
            or required > _BIND_LIMIT
            or dialect != "sqlite"
            and count + required > _BIND_LIMIT
        ):
            yield tuple(batch), False, None
            batch, count = [], 0
        if required > _BIND_LIMIT:
            yield (selector,), True, None
        else:
            batch.append(selector)
            count += required
    if batch:
        yield tuple(batch), False, None


def _group(rows, count):
    groups, positions = {}, [[] for _ in range(count)]
    for row in rows:
        index, ordinal = int(row["selector_index"]), int(row["ordinal"])
        if not 0 <= index < count or ordinal < 1:
            raise BraneValidationError("Relation selector result is invalid.")
        key = index, ordinal
        record = {field: row[field] for field in _FIELDS}
        if key not in groups:
            groups[key] = record, []
            positions[index].append(ordinal)
        current, participants = groups[key]
        if current != record:
            raise BraneValidationError("Relation selector rows conflict.")
        if row["position"] is not None:
            participants.append({field: row[field] for field in _PARTICIPANTS})
    for ordinals in positions:
        if ordinals != list(range(1, len(ordinals) + 1)):
            raise BraneValidationError("Relation selector order is invalid.")
    return groups, positions


def _packed_groups(rows, count, decode):
    results = [{} for _ in range(count)]
    seen = set()
    for row in rows:
        identity = row["id"]
        if identity in seen:
            raise BraneValidationError("Relation set returned a duplicate graph.")
        seen.add(identity)
        participants = unpack(row["participant_rows"])
        if any(type(item.get("position")) is not int for item in participants):
            raise BraneValidationError("Relation participant position is invalid.")
        participants.sort(key=lambda item: item["position"])
        relation = decode({field: row[field] for field in _FIELDS}, participants)
        for selected in unpack(row["selector_refs"]):
            index, ordinal = selected.get("selector_index"), selected.get("ordinal")
            if (
                type(index) is not int
                or not 0 <= index < count
                or type(ordinal) is not int
                or ordinal < 1
                or ordinal in results[index]
            ):
                raise BraneValidationError("Relation selector result is invalid.")
            results[index][ordinal] = relation
    for result in results:
        if sorted(result) != list(range(1, len(result) + 1)):
            raise BraneValidationError("Relation selector order is invalid.")
    return tuple(tuple(result[i] for i in sorted(result)) for result in results)


def _oversized(connection, selector, dialect, decode):
    """Page indexed candidates without an arity cap or padded point fallback.

    Compare raw complete participants before decoding: unrelated malformed
    candidates were excluded by the original exact point predicate too.
    """
    matching = type(selector) is RelationMatch
    if matching:
        anchor = _anchor(selector)
        window = RelationTargetWindow(
            anchor.target_type.value, anchor.target_id, (selector.relation_type,), 101
        )
        expected = tuple(
            (p.role, p.target_type.value, p.target_id, p.position) for p in selector.participants
        )
        kinds, limit = (selector.relation_type,), 1
    else:
        window = RelationTargetWindow(selector.target_type, selector.target_id, (), 101)
        kinds, limit = selector.relation_types, selector.limit
    found, after = [], None
    while True:
        sql, parameters = _query(
            (window,),
            dialect,
            after=after,
            participant_count=len(selector.participants) if matching else None,
            unfiltered_types=not matching,
        )
        groups, positions = _group(_rows(connection, sql, parameters, dialect), 1)
        for ordinal in positions[0]:
            record, participants = groups[0, ordinal]
            if record["relation_type"] not in kinds:
                continue
            if (
                matching
                and tuple(tuple(row[field] for field in _PARTICIPANTS) for row in participants)
                != expected
            ):
                continue
            found.append(decode(record, participants))
            if len(found) == limit:
                return tuple(found)
        if len(positions[0]) < 101:
            return tuple(found)
        record = groups[0, positions[0][-1]][0]
        cursor = record["created_at"], record["id"]
        if cursor == after:
            raise BraneValidationError("Relation candidate cursor did not advance.")
        after = cursor


def read_relation_matches(connection, selectors, *, dialect, decode, store=None):
    """Native-only implementation; decode is the adapter's existing row decoder."""
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Relation set adapter is unavailable.")
    if type(selectors) is not tuple or any(
        type(selector) not in (RelationMatch, RelationTargetWindow) for selector in selectors
    ):
        raise ValueError("Relation selectors must be an exact tuple of typed selectors.")
    if store is not None and store._connection is connection:
        from branespace.data_layer.common.agent_custody.terminal.run_events import (
            model_relation_windows,
        )

        acquired = model_relation_windows(store, selectors, dialect)
        if acquired is not NotImplemented:
            return acquired
    selected = tuple(
        (index, selector)
        for index, selector in enumerate(selectors)
        if type(selector) is RelationMatch or selector.relation_types
    )
    acquired = []
    for batch, oversized, compact in _batches(tuple(selector for _, selector in selected), dialect):
        if oversized:
            acquired.append(_oversized(connection, batch[0], dialect, decode))
            continue
        sql, parameters = _query(batch, dialect, compact=compact)
        rows = _rows(connection, sql, parameters, dialect)
        if len(batch) > 1:
            acquired.extend(_packed_groups(rows, len(batch), decode))
        else:
            groups, positions = _group(rows, len(batch))
            acquired.extend(
                tuple(decode(*groups[index, ordinal]) for ordinal in ordinals)
                for index, ordinals in enumerate(positions)
            )
    result = [()] * len(selectors)
    for (index, _), values in zip(selected, acquired, strict=True):
        result[index] = values
    return tuple(result)


def read_exact_events(connection, identities, *, dialect, decode):
    """Aligned exact-ID reads; missing and repeated inputs retain their positions."""
    from branespace.kernel.domain.substrate.events import EventValidationError, require_non_empty

    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Event set adapter is unavailable.")
    if type(identities) is not tuple:
        raise ValueError("Event identities must be an exact tuple.")
    identities = tuple(require_non_empty("event_id", value) for value in identities)
    found, unique = {}, tuple(dict.fromkeys(identities))
    requested = set(unique)
    for row in _exact_rows(
        connection,
        unique,
        table="events",
        fields=("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
        dialect=dialect,
    ):
        event = decode(row)
        if event.id not in requested or event.id in found:
            raise EventValidationError("Exact event lookup returned conflicting identities.")
        found[event.id] = event
    return tuple(found.get(identity) for identity in identities)


def _exact_rows(connection, identities, *, table, fields, dialect):
    """Transport ordinary identities as one inert set, independent of bind limits."""
    if not identities:
        return ()
    columns = ",".join("t." + field for field in fields)
    if all(len(value.encode("utf-8")) <= 4000 for value in identities):
        cte, parameters = selector_table(
            "ids", [(value,) for value in identities], ("identity_id",), dialect=dialect
        )
        # SQLite's CROSS JOIN fixes the small selector side as the outer loop.
        join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
        query = "WITH " + cte + " SELECT " + columns + f" FROM rel_set_ids s {join} {table} t ON "
        query += _equal("t.id", "s.identity_id", dialect)
        return _rows(connection, query, parameters, dialect)
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    result = []
    # Exceptional unbounded identities retain the original exact scalar binds;
    # rowset text limits must never truncate or silently exclude their values.
    for offset in range(0, len(identities), 256):
        parameters = {
            f"exact_id_{i}": value for i, value in enumerate(identities[offset : offset + 256])
        }
        query = (
            "SELECT "
            + columns
            + f" FROM {table} t WHERE "
            + " OR ".join(_equal("t.id", bind(name), dialect) for name in parameters)
        )
        result.extend(_rows(connection, query, parameters, dialect))
    return result


_HEAD = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")


_PARTICIPANT = ("position", "role", "target_type", "target_id")


def group_relation_rows(rows):
    """Retain each first head and all its participants, including heads with no members."""
    grouped = {}
    for row in rows:
        _, participants = grouped.setdefault(
            row["id"], ({field: row[field] for field in _FIELDS}, [])
        )
        if row["position"] is not None:
            participants.append({field: row[field] for field in _PARTICIPANTS})
    return grouped


def validate_adjacency_window(limit, after_sequence, before_sequence):
    if type(limit) is not int or not 1 <= limit <= 101:
        raise RelationReadError("relation window limit must be between 1 and 101.")
    if after_sequence is not None and before_sequence is not None:
        raise RelationReadError("relation window cursors are mutually exclusive.")
    for value, minimum in ((after_sequence, 0), (before_sequence, 1)):
        if value is not None and (type(value) is not int or not minimum <= value <= (1 << 63) - 1):
            raise RelationReadError("relation window cursor is invalid.")


def relation_read_result(record, participants, *, decode) -> RelationReadResult:
    relation, error = None, None
    try:
        relation = decode(record, participants)
    except TypeError, ValueError:
        error = "relation registry contains invalid data."
    return RelationReadResult(
        relation_id=record["id"],
        relation_type=record["relation_type"],
        source_event_id=record["source_event_id"],
        created_at=record["created_at"],
        relation=relation,
        error=error,
    )


def read_relation_page(connection, heads, parameters, *, dialect, decode, collation=""):
    """The inner page limits relations before the outer join expands participants.

    Keep empty and damaged heads for the caller's ordinary strict or diagnostic
    decoder. Native ordering applies to both the page and its returned heads.
    """
    table = (
        "[__core__].[relation_participants]" if dialect == "sqlserver" else "relation_participants"
    )
    query = (
        "SELECT "
        + ",".join("h." + name for name in _HEAD)
        + ","
        + ",".join("p." + name for name in _PARTICIPANT)
        + f" FROM ({heads}) h LEFT JOIN {table} p ON p.relation_id=h.id"
        + f" ORDER BY h.created_at{collation},h.id{collation},p.position"
    )
    if dialect in {"sqlite", "postgresql"}:
        with closing(connection.execute(query, parameters)) as cursor:
            return _decode_page(cursor, decode)
    native = import_module(f"branespace.data_layer.{dialect}.database.statements")
    return _decode_page(native.rows(connection, query, parameters), decode)


def _decode_page(rows, decode):
    page = []
    head = None
    participants = []
    for row in rows:
        if head is None or head["id"] != row["id"]:
            if head is not None:
                page.append(decode(head, participants))
            head = {name: row[name] for name in _HEAD}
            participants = []
        if row["position"] is not None:
            participants.append({name: row[name] for name in _PARTICIPANT})
    if head is not None:
        page.append(decode(head, participants))
    return tuple(page)
