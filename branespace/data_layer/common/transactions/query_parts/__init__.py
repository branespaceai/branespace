"""Compose finite trusted adapter query parts; no request supplies SQL.

Each semantic owner provides bounded scalar keys and independently decoded
canonical rows. Oracle and SQL Server retain separate owner join plans.
"""

import re
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module

from branespace.data_layer.common.transactions.query_parts.skill_events import runtime_event_guard
from branespace.kernel.domain.extensions.preparation_changes import preparation_event_filter


def cursor_records(cursor, limit):
    """Materialize bounded rows once without name lookups on sequence rows.

    SQLite Row implements sequence iteration but scans names for each keyed
    access. Mapping rows (including PostgreSQL dict rows) already have keys.
    Closed queries must give each column its own unambiguous name.
    """
    names = tuple(column[0] for column in cursor.description)
    if len(set(names)) != len(names):
        raise ValueError("Closed acquisition has ambiguous columns.")
    return tuple(
        dict(row) if isinstance(row, Mapping) else dict(zip(names, row, strict=True))
        for row in cursor.fetchmany(limit)
    )


def owned_resource_queries(*, dialect, ownership_fields, fact_columns):
    """Join one private projection to its complete canonical ownership evidence.

    Fields are fixed adapter constants. The native ownership owner still checks
    exclusions and validates these rows; missing graph rows must not conceal an
    existing ownership projection. Two candidate relations and four participants
    preserve the original ambiguity/overflow witnesses.
    """
    if dialect not in {"sqlite", "postgresql", "mysql", "oracle", "sqlserver"}:
        raise ValueError("Unknown private ownership dialect.")

    def table(name):
        return f"[__core__].[{name}]" if dialect == "sqlserver" else name

    def bind(name):
        return ":" + name if dialect in {"sqlite", "oracle"} else f"%({name})s"

    def bounded(sql, limit):
        if dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
        return sql + (
            f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}"
        )

    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    candidate_hint = (
        "/*+ LEADING(p r) USE_NL(r) INDEX(p relation_participants_target_idx) INDEX(r) */ "
        if dialect == "oracle"
        else ""
    )
    graph_hint = (
        "/*+ LEADING(o n c r e p) USE_NL(n c r e p) "
        "INDEX(o) INDEX(n) INDEX(c) INDEX(r) INDEX(e) INDEX(p) */ "
        if dialect == "oracle"
        else ""
    )
    candidates = bounded(
        f"SELECT {candidate_hint}r.id FROM {table('relation_participants')} p {join} {table('relations')} r "
        "ON r.id=p.relation_id WHERE p.target_type='brane' AND p.role='resource' "
        f"AND p.target_id={bind('resource_id')} AND r.relation_type={bind('kind')}",
        2,
    )
    fields = [f"o.{name} AS owned_{name}" for name in ownership_fields]
    fields += [
        f"{alias}.{name} AS {alias}_{name}"
        for alias, names in fact_columns.items()
        for name in names
    ]
    query = bounded(
        "SELECT " + graph_hint + ",".join(fields) + ","
        "(SELECT COUNT(*) FROM ownership_candidates) AS candidate_count,"
        "(SELECT MIN(id) FROM ownership_candidates) AS candidate_id "
        f"FROM {table('resource_ownerships')} o "
        f"LEFT JOIN {table('branes')} n ON n.id=o.resource_id "
        f"LEFT JOIN {table('events')} c ON c.id=n.source_event_id "
        f"LEFT JOIN {table('relations')} r ON r.id=o.ownership_relation_id "
        f"LEFT JOIN {table('events')} e ON e.id=o.source_event_id "
        f"LEFT JOIN {table('relation_participants')} p ON p.relation_id=r.id "
        f"WHERE o.resource_id={bind('resource_id')} AND o.principal_id={bind('principal_id')} "
        f"AND o.private_space_id={bind('private_space_id')} ORDER BY p.position",
        4,
    )
    return candidates, query


def owned_resource_statement(*, dialect, ownership_fields, fact_columns):
    candidates, evidence = owned_resource_queries(
        dialect=dialect,
        ownership_fields=ownership_fields,
        fact_columns=fact_columns,
    )
    return f"WITH ownership_candidates AS ({candidates}) {evidence}"


def oracle_keyed_hint(expressions):
    """Keep exact payload joins driven by the owner's finite scalar key set.

    Only simple qualified columns identify payload aliases. Other expressions
    and subqueries keep their own plans; all fragments come from closed adapters.
    """
    aliases = dict.fromkeys(
        match[1]
        for expression in expressions
        if (match := re.fullmatch(r"([A-Za-z][A-Za-z0-9_]*)\.[A-Za-z][A-Za-z0-9_]*", expression))
        and match[1] != "k"
    )
    return (
        "/*+ LEADING(k) "
        + " ".join(f"USE_NL({alias}) INDEX({alias})" for alias in aliases)
        + " */ "
    )


def owner_branches(ctes, owners, *, dialect):
    """Keep bounded owner plans independent; UNION ALL supports native CLOBs.

    A single outer join graph across all participants made even EXPLAIN exceed
    the native call budget. This shape changes neither an owner's key
    deduplication nor its payload joins. Role namespaces are disjoint, and UNION
    ALL preserves duplicate evidence for the pure decoders to reject.
    """
    columns = []
    selections = []
    for index, (keys, fields, joins) in enumerate(owners):
        if not keys:
            # Staged ceremony locators contribute CTEs for another owner, not
            # an evidence row of their own.
            if fields or joins:
                raise ValueError
            continue
        selection = {}
        for field in fields:
            expression, separator, name = field.rpartition(" AS ")
            if not separator or name in columns or name in selection:
                raise ValueError
            selection[name] = expression
        columns.extend(selection)
        name = f"closed_owner_keys_{index}"
        ctes.append(
            name + "(record_role,record_key,record_position) AS (" + " UNION ".join(keys) + ")"
        )
        selections.append((name, selection, joins))
    branches = []
    for name, selection, joins in selections:
        fields = (selection.get(column, "NULL") + " AS " + column for column in columns)
        branches.append(
            "SELECT "
            + (oracle_keyed_hint(selection.values()) if dialect == "oracle" else "")
            + "k.record_role,k.record_key,k.record_position,"
            + ",".join(fields)
            + " FROM "
            + name
            + " k "
            + " ".join(joins)
        )
    return columns, branches


def _owner_statement(ctes, owners, *, dialect, maximum_rows):
    _, branches = owner_branches(ctes, owners, dialect=dialect)
    return (
        "WITH "
        + ", ".join(ctes)
        + (
            f" SELECT TOP ({maximum_rows + 1}) * FROM ("
            if dialect == "sqlserver"
            else " SELECT * FROM ("
        )
        + " UNION ALL ".join(branches)
        + (
            ") AS phase_owners"
            if dialect == "sqlserver"
            else f") AS phase_owners LIMIT {maximum_rows + 1}"
            if dialect in ("sqlite", "mysql")
            else ") FETCH FIRST :closed_maximum_rows ROWS ONLY"
        )
    )


def conditional_clock_parts(clock_part, parts, known_clock, *, dialect):
    """Always return this statement's clock. Fetch payload rows only on a miss."""
    if known_clock is None:
        return (*parts, clock_part)
    ctes, keys, columns, joins, parameters = clock_part
    selectors = "record_role,record_key,record_position"
    evidence = (
        "SELECT k.record_role,k.record_key,k.record_position,"
        + ",".join(columns)
        + " FROM ("
        + " UNION ".join(keys)
        + ") k "
        + " ".join(joins)
    )
    values = (known_clock,) if type(known_clock) is int else known_clock
    names = (
        ("revision",)
        if len(values) == 1
        else ("namespace", "revision", "commit_scn")[: len(values)]
    )
    if not 1 <= len(values) == len(names) <= 3:
        raise ValueError("Invalid committed clock coordinates.")
    bind = (
        (lambda name: ":" + name)
        if dialect in ("oracle", "sqlite")
        else (lambda name: "%(" + name + ")s")
    )
    conditions = [f"committed_change_{name}={bind('known_clock_' + name)}" for name in names]
    params = {
        **parameters,
        **{"known_clock_" + name: value for name, value in zip(names, values, strict=True)},
    }
    coordinates = tuple(column.rsplit(" AS ", 1)[1] for column in columns)
    clock = (
        [
            *ctes,
            "retained_payload_clock AS (" + evidence + ")",
            "retained_payload_hit AS (SELECT 1 AS matched FROM retained_payload_clock WHERE "
            + " AND ".join(conditions)
            + ")",
        ],
        ["SELECT " + selectors + " FROM retained_payload_clock"],
        [f"rc.{name} AS {name}" for name in coordinates],
        [
            "LEFT JOIN retained_payload_clock rc ON k.record_role=rc.record_role AND k.record_key=rc.record_key"
        ],
        params,
    )
    # Keep every owner's original joins and selectors. An absent or damaged clock
    # still reaches the adapter's clock decoder and cannot authorize a cached answer.
    gated = [clock]
    for index, part in enumerate(parts):
        definitions, selectors, fields, links, bindings = part
        if not selectors:
            gated.append(part)
            continue
        source = f"retained_candidates_{index}"
        candidates = (
            source
            + "(record_role,record_key,record_position) AS ("
            + " UNION ".join(selectors)
            + ")"
        )
        query = f"SELECT record_role,record_key,record_position FROM {source} "
        gated.append(
            (
                [*definitions, candidates],
                [query + "WHERE NOT EXISTS (SELECT 1 FROM retained_payload_hit)"],
                fields,
                links,
                bindings,
            )
        )
    return tuple(gated)


def statement(parts, *, dialect, maximum_rows, independent_owners=False):
    """Bind fresh values to a bounded memo of trusted SQL shapes only.

    Parameters never enter the memo, including scalar IDs and JSON selectors.
    Every execution still reads the caller's current native snapshot. Reusing
    this compiler output changes neither row bounds nor duplicate evidence.
    """
    parameters, shape = {}, []
    for part in parts:
        if type(part) not in (tuple, list) or len(part) != 5:
            raise ValueError
        *fragments, values = part
        if set(parameters).intersection(values):
            raise ValueError
        parameters.update(values)
        shape.append(tuple(tuple(fragment) for fragment in fragments))
    if dialect == "oracle":
        if "closed_maximum_rows" in parameters:
            raise ValueError("Closed acquisition bound collides with an owner.")
        parameters["closed_maximum_rows"] = maximum_rows + 1
    return _compiled_statement(tuple(shape), dialect, maximum_rows, independent_owners), parameters


@lru_cache(maxsize=128)
def _compiled_statement(parts, dialect, maximum_rows, independent_owners):
    if type(maximum_rows) is not int or maximum_rows < 1:
        raise ValueError("Closed acquisition bound is invalid.")
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError
    ctes, keys, columns, joins, owners = [], [], [], [], []
    for part_ctes, part_keys, part_columns, part_joins in parts:
        ctes.extend(part_ctes)
        keys.extend(part_keys)
        selected = tuple(
            column
            for column in part_columns
            if column not in ("k.record_role", "k.record_key", "k.record_position")
        )
        columns.extend(selected)
        joins.extend(part_joins)
        owners.append((part_keys, selected, part_joins))
    if not ctes or not keys or not columns:
        raise ValueError
    if dialect in ("oracle", "sqlserver") or dialect in ("sqlite", "mysql") and independent_owners:
        return _owner_statement(ctes, owners, dialect=dialect, maximum_rows=maximum_rows)
    ctes.append("closed_keys AS (" + " UNION ".join(keys) + ")")
    return (
        "WITH " + ", ".join(ctes) + " SELECT "
        "k.record_role,k.record_key,k.record_position,"
        + ",".join(columns)
        + " FROM closed_keys k "
        + " ".join(joins)
        + f" LIMIT {maximum_rows + 1}"
    )


def admitted_records(
    components, *, read, history, cursor=None, parts=(), maximum_rows, independent_owners=False
):
    """Acquire the admission and disjoint payload owners at one visibility cut."""
    if components.storage_acquire is not None:
        return components.storage_acquire(
            read=read,
            expected_history=history,
            cursor=cursor,
            parts=parts,
            maximum_rows=maximum_rows,
        )
    sql, values = statement(
        (components.storage_parts(expected_history=history, cursor=cursor), *parts),
        dialect=components.dialect,
        maximum_rows=maximum_rows,
        independent_owners=independent_owners,
    )
    return read(sql, values)


def _frontier_prefix(namespace, index):
    if (
        type(namespace) is not str
        or re.fullmatch(r"[a-z][a-z0-9_]{0,47}", namespace) is None
        or type(index) is not int
        or not 0 <= index < 16
    ):
        raise ValueError("Preparation frontier identifier is invalid.")
    return f"{namespace}_{index}_"


def preparation_frontier_part(cursor, index, *, runtime_only, dialect, namespace, full_event=False):
    """Bind the current cursor to the fixed adapter's bounded suffix query."""
    prefix = _frontier_prefix(namespace, index)
    if (
        type(runtime_only) is not bool
        or type(full_event) is not bool
        or dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver")
    ):
        raise ValueError("Preparation frontier selector is invalid.")
    filters = preparation_event_filter(runtime_only)
    shape, constants = _preparation_frontier_shape(
        prefix, dialect, full_event, runtime_only, *filters
    )
    return (
        *shape,
        dict(constants) | {prefix + "sequence": 0 if cursor is None else cursor.sequence},
    )


@lru_cache(maxsize=128)
def _preparation_frontier_shape(prefix, dialect, full_event, runtime_only, event_types, sources):
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    parameters = {}
    filters = []
    for field, values in (("event_type", event_types), ("source", sources)):
        names = tuple(prefix + field + str(position) for position in range(len(values)))
        parameters.update(zip(names, values, strict=True))
        filters.append(field + " IN (" + ",".join(bind(name) for name in names) + ")")
    key = "SELECT '" + prefix + "row' AS record_role,'1' AS record_key,"
    key += "CAST(NULL AS bigint)" if dialect == "postgresql" else "NULL"
    key += " AS record_position" + (" FROM dual" if dialect == "oracle" else "")
    fields = ("sequence", "id", "event_type", "source")
    if full_event:
        fields += ("actor_id", "payload_json", "created_at")
    alias = prefix + "e"
    shape = (
        (
            prefix
            + "cursor AS (SELECT "
            + ",".join(fields)
            + " FROM events WHERE sequence="
            + bind(prefix + "sequence")
            + ")",
        ),
        (key,),
        tuple(f"{alias}.{name} AS {prefix}{name}" for name in fields)
        + (
            "CASE WHEN EXISTS (SELECT 1 FROM events WHERE sequence>"
            + bind(prefix + "sequence")
            + " AND ("
            + " OR ".join(filters)
            + ")"
            + (runtime_event_guard(dialect) if runtime_only else "")
            + ") THEN 1 ELSE 0 END AS "
            + prefix
            + "changed",
        ),
        (f"LEFT JOIN {prefix}cursor {alias} ON k.record_role='{prefix}row'",),
    )
    return shape, tuple(parameters.items())


def unchanged_preparation_frontiers(expected, rows, observation, *, namespace):
    """Prove empty relevant suffixes against one already validated current head.

    Each concrete owner supplies its bounded ordered (cursor, runtime_only)
    selectors and must discard every dependent payload when this returns false.
    Nonempty suffix policy belongs to the original full preparation reader.
    """
    if type(expected) is not tuple or not 1 <= len(expected) <= 16:
        raise ValueError("Preparation frontier selectors are invalid.")
    if len(rows) != len(expected):
        raise ValueError("Preparation frontier evidence is missing or ambiguous.")
    groups = {}
    for row in rows:
        role = row["record_role"]
        if role in groups or row["record_key"] != "1" or row["record_position"] is not None:
            raise ValueError("Preparation frontier evidence is malformed.")
        groups[role] = row
    ready = True
    current = observation.cursor
    for index, (cursor, runtime_only) in enumerate(expected):
        if type(runtime_only) is not bool:
            raise ValueError("Preparation frontier selector is invalid.")
        prefix = _frontier_prefix(namespace, index)
        row = groups.pop(prefix + "row", None)
        if (
            row is None
            or type(row[prefix + "changed"]) is not int
            or row[prefix + "changed"] not in (0, 1)
        ):
            raise ValueError("Preparation frontier evidence is malformed.")
        stored = tuple(row[prefix + name] for name in ("sequence", "id", "event_type", "source"))
        if stored[0] is not None and (
            type(stored[0]) is not int
            or not 1 <= stored[0] < 2**63
            or any(type(value) is not str or not value for value in stored[1:])
        ):
            raise ValueError("Preparation cursor evidence is malformed.")
        if stored[0] is None and any(value is not None for value in stored):
            raise ValueError("Preparation cursor absence is contradictory.")
        if cursor is None:
            ready = False
            continue
        previous = (cursor.sequence, cursor.event_id, cursor.event_type, cursor.event_source)
        valid = (
            previous == (0, None, None, None)
            and stored == (None, None, None, None)
            or previous == stored
        )
        if (
            (cursor.store_id, cursor.history_id) != (current.store_id, current.history_id)
            or cursor.sequence > current.sequence
            or cursor.sequence == current.sequence
            and cursor != current
        ):
            valid = False
        ready &= valid and row[prefix + "changed"] == 0
    if groups:
        raise ValueError("Preparation frontier evidence has another selector.")
    return ready


def _authority_rename(part, before, after):
    return (
        *([value.replace(before, after) for value in group] for group in part[:4]),
        {key.replace(before, after): value for key, value in part[4].items()},
    )


def _authority_settings_parts(plugin_id, index, *, dialect):
    from branespace.kernel.domain.extensions.plugin_settings import (
        PLUGIN_SETTINGS_DOCUMENT_KEY,
        PLUGIN_SETTINGS_SCOPE_TYPE,
    )

    prefix = f"authority_settings_{index}_"
    role, alias = prefix + "row", prefix + "value"
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    coordinate = PLUGIN_SETTINGS_SCOPE_TYPE, plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY
    position = "CAST(NULL AS bigint)" if dialect == "postgresql" else "NULL"
    columns = ("scope_id", "value_json", "created_at", "updated_at")
    if dialect in ("sqlite", "postgresql"):
        names = ("scope_type", "scope_id", "key")
        values = {prefix + name: value for name, value in zip(names, coordinate, strict=True)}
        selected = " AND ".join(alias + "." + name + "=" + bind(prefix + name) for name in names)
        head = " AND ".join(
            "h." + ("setting_key" if name == "key" else name) + "=" + bind(prefix + name)
            for name in names
        )
    else:
        native = import_module(f"branespace.data_layer.{dialect}.substrate.settings")
        columns += ("scope_type", "setting_key", "coordinate_key", "scope_key", "document_key")
        values = {prefix + "coordinate": native._key(coordinate)}
        selected = alias + ".coordinate_key=" + bind(prefix + "coordinate")
        head = "h.coordinate_key=" + bind(prefix + "coordinate")
    return (
        [prefix + "records AS (SELECT * FROM settings " + alias + " WHERE " + selected + ")"],
        [
            f"SELECT '{role}' AS record_role,'1' AS record_key,{position} AS record_position"
            + (" FROM dual" if dialect == "oracle" else "")
        ],
        [alias + "." + name + " AS " + prefix + name for name in columns]
        + [
            "(SELECT revision FROM settings_fact_state h WHERE "
            + head
            + ") AS "
            + prefix
            + "fact_revision"
        ],
        ["LEFT JOIN " + prefix + "records " + alias + " ON k.record_role='" + role + "'"],
        values,
    )


def _authority_settings_decode(rows, plugin_id, index, *, dialect):
    from branespace.kernel.domain.extensions.plugin_settings import (
        PLUGIN_SETTINGS_DOCUMENT_KEY,
        PLUGIN_SETTINGS_SCOPE_TYPE,
    )

    prefix = f"authority_settings_{index}_"
    if len(rows) != 1 or (
        rows[0]["record_role"],
        rows[0]["record_key"],
        rows[0]["record_position"],
    ) != (prefix + "row", "1", None):
        raise ValueError("Runtime settings evidence is missing or ambiguous.")
    value = {
        key.removeprefix(prefix): item for key, item in rows[0].items() if key.startswith(prefix)
    }
    revision = value.pop("fact_revision")
    if (
        revision is not None
        and (type(revision) is not int or not 0 <= revision < 2**63)
        or revision is None
        and value["scope_id"] is not None
    ):
        raise ValueError("Runtime settings have no protected revision head.")
    if value["scope_id"] is None:
        if any(item is not None for item in value.values()):
            raise ValueError("Runtime settings absence is contradictory.")
        return None
    if value["scope_id"] != plugin_id:
        raise ValueError("Runtime settings belong to another plugin.")
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.plugin_settings.store import _snapshot_from_row

        return _snapshot_from_row(value)
    module = import_module(f"branespace.data_layer.{dialect}.extensions.settings")
    if dialect != "postgresql":
        native = import_module(f"branespace.data_layer.{dialect}.substrate.settings")
        native._require_coordinate(
            value, (PLUGIN_SETTINGS_SCOPE_TYPE, plugin_id, PLUGIN_SETTINGS_DOCUMENT_KEY)
        )
    return module._snapshot(value)
