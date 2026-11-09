"""Set forms of existing relation reads within the caller's native custody.

Only selector batches are bounded. Every selected relation keeps its complete
participant rows and the original decoder, including malformed-row failures.
"""

import re
from importlib import import_module

from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow

_CHUNK_SIZE = 16
_BIND_LIMIT = 900
_FIELDS = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANTS = ("role", "target_type", "target_id", "position")


def _equal(field, parameter, dialect):
    comparison = field + "=" + parameter
    if dialect == "sqlserver":
        # SQL Server pads strings for equality even under a binary collation.
        comparison += f" AND DATALENGTH({field})=DATALENGTH({parameter})"
    return "(" + comparison + ")"


def _rows(connection, sql, parameters, dialect):
    if dialect in ("mysql", "oracle", "sqlserver"):
        native = import_module(f"branespace.data_layer.{dialect}.database.statements")
        return native.rows(connection, sql, parameters)
    cursor = connection.execute(sql, parameters)
    try:
        return cursor.fetchall()
    finally:
        cursor.close()


def relation_selection_parts(selectors, dialect, *, after=None, participant_count=None, unfiltered_types=False):
    """Original ordered point/window selection, without materializing its rows."""
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else (
        lambda name: "%(" + name + ")s"
    )
    parameters, ctes, selected = {}, [], []
    for index, selector in enumerate(selectors):
        prefix = f"rel_set_{index}_"

        def value(name, content, prefix=prefix):
            parameters[prefix + name] = content
            return bind(prefix + name)

        if type(selector) is RelationMatch:
            anchor = selector.participants[-1]
            target_type, target_id = anchor.target_type.value, anchor.target_id
            predicates = [_equal("r.relation_type", value("kind", selector.relation_type), dialect)]
            predicates.append("(SELECT COUNT(*) FROM relation_participants p "
                "WHERE p.relation_id=r.id)=" + value("count", len(selector.participants)))
            # Positions and total cardinality retain the exact original multiset,
            # including rejection of extra/misordered/competing participants.
            for position, participant in enumerate(selector.participants):
                predicates.append("EXISTS (SELECT 1 FROM relation_participants p "
                    "WHERE p.relation_id=r.id AND " + " AND ".join(
                        (_equal("p." + name, value(f"p{position}_{name}", content), dialect)
                         if name != "position" else "p.position=" + value(f"p{position}_{name}", content))
                        for name, content in (
                            ("position", participant.position), ("role", participant.role),
                            ("target_type", participant.target_type.value),
                            ("target_id", participant.target_id),
                        )
                    ) + ")")
            limit = 1
        else:
            target_type, target_id = selector.target_type, selector.target_id
            predicates = ["(" + " OR ".join(
                _equal("r.relation_type", value(f"kind{position}", kind), dialect)
                for position, kind in enumerate(selector.relation_types)
            ) + ")" if selector.relation_types else ("1=1" if unfiltered_types else "1=0")]
            limit = selector.limit
        ctes.append(f"rel_set_anchor_{index} AS (SELECT DISTINCT relation_id "
            "FROM relation_participants p WHERE "
            + _equal("p.target_type", value("anchor_type", target_type), dialect)
            + " AND " + _equal("p.target_id", value("anchor_id", target_id), dialect) + ")")
        if after is not None:
            created, identity = value("after_created", after[0]), value("after_id", after[1])
            predicates.append(f"(r.created_at>{created} OR (r.created_at={created} AND r.id>{identity}))")
        if participant_count is not None:
            predicates.append("(SELECT COUNT(*) FROM relation_participants p "
                "WHERE p.relation_id=r.id)=" + value("count", participant_count))
        ctes.append(f"rel_set_{index} AS (SELECT r.id,ROW_NUMBER() OVER "
            f"(ORDER BY r.created_at,r.id) AS ordinal FROM rel_set_anchor_{index} a "
            "JOIN relations r ON r.id=a.relation_id WHERE "
            + " AND ".join(predicates) + ")")
        selected.append(f"SELECT {index} AS selector_index,id,ordinal FROM rel_set_{index} "
            f"WHERE ordinal<={limit}")
    ctes.append("rel_set_selected AS (" + " UNION ALL ".join(selected) + ")")
    return ctes, parameters


def _query(selectors, dialect, *, after=None, participant_count=None, unfiltered_types=False):
    ctes, parameters = relation_selection_parts(
        selectors, dialect, after=after, participant_count=participant_count,
        unfiltered_types=unfiltered_types,
    )
    sql = ("WITH " + ",".join(ctes)
        + " SELECT s.selector_index,s.ordinal,"
        + ",".join("r." + field for field in _FIELDS) + ","
        + ",".join("p." + field for field in _PARTICIPANTS)
        + " FROM rel_set_selected s JOIN relations r ON r.id=s.id "
        "LEFT JOIN relation_participants p ON p.relation_id=r.id "
        "ORDER BY s.selector_index,s.ordinal,p.position")
    return sql, parameters


def _binding_count(sql, dialect):
    pattern = r":[a-z][a-z0-9_]*" if dialect in ("sqlite", "oracle") else r"%\([a-z][a-z0-9_]*\)s"
    return len(re.findall(pattern, sql))


def _batches(selectors, dialect):
    batch, count = [], 0
    for selector in selectors:
        sql, _ = _query((selector,), dialect)
        required = _binding_count(sql, dialect)
        if batch and (len(batch) == _CHUNK_SIZE or count + required > _BIND_LIMIT):
            yield tuple(batch), False
            batch, count = [], 0
        if required > _BIND_LIMIT:
            yield (selector,), True
        else:
            batch.append(selector)
            count += required
    if batch:
        yield tuple(batch), False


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


def _oversized(connection, selector, dialect, decode):
    """Page indexed candidates without an arity cap or padded point fallback.

    Compare raw complete participants before decoding: unrelated malformed
    candidates were excluded by the original exact point predicate too.
    """
    matching = type(selector) is RelationMatch
    if matching:
        anchor = selector.participants[-1]
        window = RelationTargetWindow(anchor.target_type.value, anchor.target_id,
            (selector.relation_type,), 101)
        expected = tuple((p.role, p.target_type.value, p.target_id, p.position)
            for p in selector.participants)
        kinds, limit = (selector.relation_type,), 1
    else:
        window = RelationTargetWindow(selector.target_type, selector.target_id, (), 101)
        kinds, limit = selector.relation_types, selector.limit
    found, after = [], None
    while True:
        sql, parameters = _query((window,), dialect, after=after,
            participant_count=len(selector.participants) if matching else None,
            unfiltered_types=not matching)
        groups, positions = _group(_rows(connection, sql, parameters, dialect), 1)
        for ordinal in positions[0]:
            record, participants = groups[0, ordinal]
            if record["relation_type"] not in kinds:
                continue
            if matching and tuple(tuple(row[field] for field in _PARTICIPANTS)
                    for row in participants) != expected:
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


def read_relation_matches(connection, selectors, *, dialect, decode):
    """Native-only implementation; decode is the adapter's existing row decoder."""
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Relation set adapter is unavailable.")
    if type(selectors) is not tuple or any(
        type(selector) not in (RelationMatch, RelationTargetWindow) for selector in selectors
    ):
        raise ValueError("Relation selectors must be an exact tuple of typed selectors.")
    selected = tuple((index, selector) for index, selector in enumerate(selectors)
        if type(selector) is RelationMatch or selector.relation_types)
    acquired = []
    for batch, oversized in _batches(tuple(selector for _, selector in selected), dialect):
        if oversized:
            acquired.append(_oversized(connection, batch[0], dialect, decode))
            continue
        sql, parameters = _query(batch, dialect)
        groups, positions = _group(_rows(connection, sql, parameters, dialect), len(batch))
        acquired.extend(tuple(decode(*groups[index, ordinal]) for ordinal in ordinals)
            for index, ordinals in enumerate(positions))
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
    bind = (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else (
        lambda name: "%(" + name + ")s"
    )
    results = []
    for offset in range(0, len(identities), 256):
        batch = identities[offset:offset + 256]
        parameters = {f"event_set_{index}": identity for index, identity in enumerate(batch)}
        sql = "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at FROM events "
        sql += "WHERE (" + " OR ".join(
            _equal("id", bind(name), dialect) for name in parameters
        ) + ")" if dialect == "sqlserver" else (
            "WHERE id IN (" + ",".join(bind(name) for name in parameters) + ")"
        )
        found = {}
        for row in _rows(connection, sql, parameters, dialect):
            event = decode(row)
            if event.id in found:
                raise EventValidationError("Exact event lookup returned duplicate identities.")
            found[event.id] = event
        results.extend(found.get(identity) for identity in batch)
    return tuple(results)
