"""Persist ordered canonical events and their brane, relation and ownership projections."""

import json
from collections import defaultdict
from itertools import zip_longest

from branespace.data_layer.agent_custody.graph_sets import (
    ordered_events,
    projection_document,
    rowsets,
    write,
)
from branespace.data_layer.agent_custody.graph_sets.ordered_events import (
    _ordered_values,
    ordered_server_statements,
    original_event_store,
)
from branespace.data_layer.agent_custody.graph_sets.projection_document import projection_documents
from branespace.data_layer.agent_custody.graph_sets.rowsets import (
    event_decoder,
    packed_rows,
    selector_table,
    unpack,
)
from branespace.data_layer.agent_custody.graph_sets.write import (
    _graph_rows,
    _graph_table,
    _projection_rows,
    _value_rows,
)
from branespace.data_layer.transactions.canonical_commands import capture_command_implementations
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_NODES = ("id", "brane_type", "source_event_id")
_OWNERS = (
    "resource_id",
    "principal_id",
    "private_space_id",
    "ownership_relation_id",
    "source_event_id",
)
_HEADER = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_MEMBER = ("position", "role", "target_type", "target_id")


def write_graph(writer, store, events, *, allowed, nodes, links, owners=()):
    """Indices bind projections to the actual generated event at that position.

    Decline before mutation when the native profile cannot represent the input.
    The enclosing operation owns rollback and applies its normal policy.
    """
    if (
        not 1 <= len(events) <= 32
        or sum(len(draft.participants) for _, draft, _ in links) > 128
        or not original_event_store(writer, store)
    ):
        return NotImplemented
    values = _ordered_values(writer.dialect, events, allowed)
    if values is None:
        return NotImplemented
    branes = tuple((key, kind, values[index][0]) for key, kind, index in nodes)
    edges = tuple((key, values[index][0], draft) for key, draft, index in links)
    ownerships = tuple((*item[:-1], values[item[-1]][0]) for item in owners)
    if writer.dialect in {"sqlite", "mysql"}:
        documents = tuple(projection_documents(edges, ()))
        if len(documents) > 1 or documents and documents[0][1] is not None:
            return NotImplemented
        entries = documents[0][0] if documents else "[]"

        def encode(rows):
            return json.dumps(rows, ensure_ascii=True, separators=(",", ":"))

        args = (encode(values), encode(branes), entries, encode(ownerships))
        if writer.dialect == "sqlite":
            writer.connection.execute(
                "INSERT INTO ordered_graph_commands(facts,nodes,links,owners) VALUES (?,?,?,?)",
                args,
            ).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(writer.connection, "CALL core_write_ordered_graph(%s,%s,%s,%s)", args)
    else:
        tables = (
            ("branes", _NODES, branes),
            *_projection_rows(edges),
            ("resource_ownerships", _OWNERS, ownerships),
        )
        if writer.dialect == "postgresql":
            _postgres_graph(writer, values, tables)
        else:
            _server_graph(writer, values, tables)
    return _receipt(writer, events, values, nodes, links, owners)


def _postgres_graph(writer, values, tables):
    columns = ("ordinal", "id", "event_type", "actor_id", "source", "payload_json")
    source, params = _value_rows(
        writer, "e", columns, tuple((i, *row) for i, row in enumerate(values))
    )
    ctes = [
        "graph_facts(" + ",".join(columns) + ") AS (" + source + ")",
        "written_events AS (INSERT INTO events(id,event_type,actor_id,source,payload_json) "
        "SELECT id,event_type,actor_id,source,payload_json FROM graph_facts ORDER BY ordinal RETURNING id)",
    ]
    expected = {"events": len(values)}
    dependencies = {
        "branes": ("events", "source_event_id"),
        "relations": ("events", "source_event_id"),
        "relation_participants": ("relations", "relation_id"),
        "resource_ownerships": ("relations", "ownership_relation_id"),
    }
    for position, (table, fields, rows) in enumerate(tables):
        if not rows:
            continue
        source, binds = _value_rows(writer, "p" + str(position), fields, rows)
        params.update(binds)
        relation, key = dependencies[table]
        ctes += [
            f"src_{table}(" + ",".join(fields) + ") AS (" + source + ")",
            f"written_{table} AS (INSERT INTO {table} ("
            + ",".join(fields)
            + f") SELECT t.* FROM src_{table} t "
            f"JOIN written_{relation} d ON d.id=t.{key} RETURNING " + fields[0] + ")",
        ]
        expected[table] = len(rows)
    counts = ",".join(f"(SELECT COUNT(*) FROM written_{kind}) AS {kind}" for kind in expected)
    actual = _graph_rows(writer, "WITH " + ",".join(ctes) + " SELECT " + counts, params)
    if len(actual) != 1 or any(actual[0][key] != size for key, size in expected.items()):
        raise TransactionScopeError("Ordered graph projection is incomplete.")


def _server_graph(writer, values, tables):
    statements, params, clobs = ordered_server_statements(writer, values)
    statements = list(statements)
    for index, (table, fields, rows) in enumerate(tables):
        if not rows:
            continue
        source, binds = _value_rows(writer, "g" + str(index), fields, rows)
        params.update(binds)
        insert = f"INSERT INTO {_graph_table(writer, table)} (" + ",".join(fields) + ") "
        if writer.dialect == "oracle":
            statements.extend(
                (
                    insert + source + ";",
                    f"IF SQL%ROWCOUNT<>{len(rows)} THEN RAISE_APPLICATION_ERROR(-20001,'Incomplete graph'); END IF;",
                )
            )
        else:
            statements.extend(
                (
                    f"DECLARE @g{index} TABLE (id nvarchar(512));",
                    insert + f"OUTPUT INSERTED.{fields[0]} INTO @g{index} " + source + ";",
                    f"IF (SELECT COUNT(*) FROM @g{index})<>{len(rows)} THROW 50001,'Incomplete graph',1;",
                )
            )
    if writer.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import execute

        execute(
            writer.connection,
            "BEGIN " + " ".join(statements) + " END;",
            params,
            clob_parameters=clobs,
        )
    else:
        result = _graph_rows(writer, " ".join(statements) + " SELECT 1 AS complete", params)
        if len(result) != 1 or result[0]["complete"] != 1:
            raise TransactionScopeError("Ordered graph write is unconfirmed.")


def _receipt(writer, expected, values, nodes, links, owners):
    projections = []
    for family in (nodes, links, owners):
        grouped = defaultdict(list)
        for *fields, index in family:
            grouped[index].append(tuple(fields))
        projections.append(grouped)
    selected, plan = [], []
    for index, value in enumerate(values):
        groups = [by_event[index] for by_event in projections]
        entries = zip_longest(*groups) if any(groups) else ((None, None, None),)
        for node, link, owner in entries:
            selected.append(
                (len(plan), value[0], node and node[0], link and link[0], owner and owner[0])
            )
            plan.append((index, node, link, owner))
    source, params = selector_table(
        "graph_receipts",
        selected,
        ("selector_index", "event_id", "brane_id", "edge_id", "resource_id"),
        dialect=writer.dialect,
    )

    def table(name):
        return _graph_table(writer, name)

    members = packed_rows(
        tuple((key, "m." + key) for key in _MEMBER),
        table("relation_participants") + " m",
        "m.relation_id=s.edge_id",
        dialect=writer.dialect,
    )
    fields = (
        ["b." + key + " AS node_" + key for key in (*_NODES, "created_at")]
        + ["r." + key + " AS edge_" + key for key in _HEADER]
        + ["o." + key + " AS own_" + key for key in _OWNERS]
    )
    rows = _graph_rows(
        writer,
        "WITH "
        + source
        + " SELECT s.selector_index,e.*,"
        + ",".join(fields)
        + ","
        + members
        + f" AS member_rows FROM rel_set_graph_receipts s JOIN {table('events')} e ON e.id=s.event_id "
        f"LEFT JOIN {table('branes')} b ON b.id=s.brane_id LEFT JOIN {table('relations')} r ON r.id=s.edge_id "
        f"LEFT JOIN {table('resource_ownerships')} o ON o.resource_id=s.resource_id ORDER BY s.selector_index",
        params,
    )
    if len(rows) != len(plan):
        raise TransactionScopeError("Ordered graph receipts are incomplete.")
    actual, branes, relations = [], {}, {}
    decode = event_decoder(writer.dialect)
    for ordinal, (row, (i, node, link, owner)) in enumerate(zip(rows, plan, strict=True)):
        fields, saved = expected[i], values[i]
        event = decode(row)
        if (
            row["selector_index"] != ordinal
            or event.id != saved[0]
            or event.event_type != fields["event_type"]
            or event.actor_id != fields["actor_id"]
            or event.source != fields["source"]
            or event.payload != fields["payload"]
            or len(actual) == i
            and actual
            and event.sequence <= actual[-1].sequence
            or len(actual) > i
            and event != actual[i]
        ):
            raise TransactionScopeError("Ordered graph event differs from its command.")
        if len(actual) == i:
            actual.append(event)
        if node is not None:
            key, kind = node
            result = Brane(**{k: row["node_" + k] for k in (*_NODES, "created_at")})
            if (result.id, result.brane_type, result.source_event_id) != (key, kind, event.id):
                raise TransactionScopeError("Ordered brane differs from its creation.")
            branes[key] = result
        if link is not None:
            key, draft = link
            participants = tuple(
                RelationParticipant(**item)
                for item in sorted(unpack(row["member_rows"]), key=lambda v: v["position"])
            )
            result = Relation(**{k: row["edge_" + k] for k in _HEADER}, participants=participants)
            if (
                result.id != key
                or result.source_event_id != event.id
                or result.relation_type != draft.relation_type
                or result.weight != draft.weight
                or result.schema_version != draft.schema_version
                or participants != draft.participants
            ):
                raise TransactionScopeError("Ordered relation differs from its creation.")
            relations[key] = result
        if owner is not None and tuple(row["own_" + key] for key in _OWNERS) != (
            *owner,
            event.id,
        ):
            raise TransactionScopeError("Ordered ownership differs from its creation.")
    return tuple(actual), branes, relations


def original_graph_command():
    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    return all(command_implementations_current(bindings) for bindings in _BINDINGS)


_BINDINGS = tuple(
    capture_command_implementations(ns)
    for ns in (
        globals(),
        vars(ordered_events),
        vars(projection_document),
        vars(rowsets),
        vars(write),
    )
)
