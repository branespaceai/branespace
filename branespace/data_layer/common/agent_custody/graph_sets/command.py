"""Persist ordered canonical events and their brane, relation and ownership projections."""

import json
from collections import defaultdict
from dataclasses import dataclass
from itertools import zip_longest

from branespace.data_layer.common.agent_custody.graph_sets import events as ordered_events
from branespace.data_layer.common.agent_custody.graph_sets import rowsets, write
from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _ordered_values,
    ordered_server_statements,
    original_event_store,
)
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import (
    event_decoder,
    packed_rows,
    selector_table,
    unpack,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    _graph_rows,
    _graph_table,
    _projection_rows,
    _value_rows,
    projection_documents,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.objects import (
    ObjectStoreIntegrityError,
    StoredObject,
    require_structured_content_reference,
    structured_content_identity,
    verified_structured_content,
)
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


@dataclass(frozen=True, slots=True)
class GraphBody:
    brane_id: str
    schema_id: str
    stored: StoredObject
    text: str

    @classmethod
    def prepare(cls, brane_id, schema_id, content):
        require_structured_content_reference(brane_id, schema_id)
        stored, text = structured_content_identity(content)
        return cls(brane_id, schema_id, stored, text)

    def parameters(self):
        return dict(
            body_brane=self.brane_id,
            body_id=self.stored.object_id.value,
            body_schema=self.schema_id,
            body_size=self.stored.size_bytes,
            body_text=self.text,
        )


def write_graph(
    writer,
    store,
    events,
    *,
    allowed,
    nodes,
    links,
    owners=(),
    body=None,
    event_id_prefix=(),
    turn=None,
    pending_input=None,
    confirm_writer=False,
    command_capture=None,
    notice=None,
    model_move=None,
):
    """Indices bind projections to the actual generated event at that position.

    Decline before mutation when the native profile cannot represent the input.
    The enclosing operation owns rollback and applies its normal policy.
    """
    handoff = turn.handoff if turn is not None else None
    new_link = handoff is not None and handoff.creates_link
    turn_index = len(events) - 1
    if handoff is not None:
        event = handoff.event()
        if new_link:
            links = (*links, handoff.edge(len(events)))
        events = (*events, event)
        allowed = allowed | {(event["event_type"], event["source"])}
    if (
        not 1 <= len(events) <= 32
        or sum(len(draft.participants) for _, draft, _ in links) > 128
        or not original_event_store(writer, store)
    ):
        return NotImplemented
    values = _ordered_values(writer.dialect, events, allowed)
    if values is None:
        return NotImplemented
    if event_id_prefix:
        from uuid import UUID

        if (
            type(event_id_prefix) is not tuple
            or len(event_id_prefix) > len(values)
            or len(set(event_id_prefix)) != len(event_id_prefix)
            or any(str(UUID(identity)) != identity for identity in event_id_prefix)
        ):
            raise TransactionScopeError("Graph event reference is invalid.")
        count = len(event_id_prefix)
        replaced = tuple(
            (identity, *row[1:])
            for identity, row in zip(event_id_prefix, values[:count], strict=True)
        )
        values = replaced + values[count:]
    if body is not None and (
        type(body) is not GraphBody or body.brane_id not in {node[0] for node in nodes}
    ):
        raise TransactionScopeError("Graph content must name a brane created by this command.")
    if body is not None and body.stored.size_bytes > 65536:
        return NotImplemented
    if pending_input is not None and (
        turn is not None
        or body is None
        or len(events) != 1
        or body.brane_id != pending_input.input_id
        or body.stored.object_id.value != pending_input.command_object_id
        or pending_input.payload() != events[0]["payload"]
    ):
        raise TransactionScopeError("Queued input projection differs from its canonical creation.")
    branes = tuple((key, kind, values[index][0]) for key, kind, index in nodes)
    edges = tuple((key, values[index][0], draft) for key, draft, index in links)
    ownerships = tuple((*item[:-1], values[item[-1]][0]) for item in owners)
    if writer.dialect in {"sqlite", "mysql"}:
        documents = tuple(projection_documents(edges[:-1] if new_link else edges, ()))
        if len(documents) > 1 or documents and documents[0][1] is not None:
            return NotImplemented
        entries = documents[0][0] if documents else "[]"

        def encode(rows):
            return json.dumps(rows, ensure_ascii=True, separators=(",", ":"))

        graph_values = values if turn is None else values[:turn_index]
        if model_move is not None:
            graph_values = values[:-1]
        args = (encode(graph_values), encode(branes), entries, encode(ownerships))
        if body is not None:
            args += tuple(body.parameters().values())
        if model_move is not None:
            model_move.write_document(writer, args, values[-1])
        elif notice is not None:
            notice.write_document(writer, args, values[0][0])
        elif pending_input is not None:
            from branespace.data_layer.common.agent_custody.inputs.transitions import (
                write_input_publication,
            )

            write_input_publication(writer, args)
        elif turn is not None:
            if handoff is None:
                turn.write_document(writer, args, values[turn_index])
            elif new_link:
                ((link_doc, _),) = projection_documents(edges[-1:], ())
                turn.write_document(
                    writer, args, values[turn_index], (values[-1][0], values[-1][4], link_doc)
                )
            else:
                turn.write_document(
                    writer, args, values[turn_index], (values[-1][0], values[-1][4])
                )
        elif writer.dialect == "sqlite":
            writer.connection.execute(
                (
                    "INSERT INTO ordered_graph_commands(facts,nodes,links,owners) VALUES (?,?,?,?)"
                    if body is None
                    else "INSERT INTO message_graph_publications VALUES (?,?,?,?,?,?,?,?,?)"
                ),
                args,
            ).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(
                writer.connection,
                (
                    "CALL core_write_ordered_graph(%s,%s,%s,%s)"
                    if body is None
                    else "CALL core_publish_message_graph(%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                ),
                args,
            )
    else:
        tables = (
            ("branes", _NODES, branes),
            *_projection_rows(edges),
            ("resource_ownerships", _OWNERS, ownerships),
        )
        if writer.dialect == "postgresql":
            _postgres_graph(
                writer,
                values,
                tables,
                body,
                turn,
                pending_input,
                notice=notice,
                model_move=model_move,
            )
        else:
            _server_graph(
                writer,
                values,
                tables,
                body,
                turn,
                pending_input,
                notice=notice,
                model_move=model_move,
            )
    projected = pending_input if handoff is None else handoff.linked
    projection_index = 0 if handoff is None else len(events) - 1
    return _receipt(
        writer,
        events,
        values,
        nodes,
        links,
        owners,
        body,
        projected,
        projection_index,
        confirm_writer=confirm_writer or pending_input is not None or notice is not None,
        turn=turn,
        command_capture=command_capture,
        notice=notice,
        model_move=model_move,
    )


def _postgres_graph(
    writer,
    values,
    tables,
    body=None,
    turn=None,
    pending_input=None,
    *,
    route=None,
    notice=None,
    model_move=None,
):
    columns = ("ordinal", "id", "event_type", "actor_id", "source", "payload_json")
    source, params = _value_rows(
        writer, "e", columns, tuple((i, *row) for i, row in enumerate(values))
    )
    facts = "SELECT id,event_type,actor_id,source,payload_json FROM graph_facts"
    if model_move is not None:
        facts += " WHERE ordinal<%(move_event_ordinal)s"
        params["move_event_ordinal"] = len(values) - 1
    ctes = [
        "graph_facts(" + ",".join(columns) + ") AS (" + source + ")",
        "written_events AS (INSERT INTO events(id,event_type,actor_id,source,payload_json) "
        + facts
        + " ORDER BY ordinal RETURNING id,sequence)",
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
    if body is not None:
        params.update(body.parameters())
        ctes.extend(
            (
                "written_body AS (INSERT INTO structured_content_objects(object_id,size_bytes,payload_text) "
                "VALUES (%(body_id)s,%(body_size)s,%(body_text)s) "
                "ON CONFLICT (object_id) DO NOTHING RETURNING object_id)",
                "written_body_ref AS (INSERT INTO structured_content_references(brane_id,object_id,schema_id) "
                "SELECT b.id,%(body_id)s,%(body_schema)s FROM written_branes b WHERE b.id=%(body_brane)s AND "
                "(EXISTS (SELECT 1 FROM written_body) OR EXISTS "
                "(SELECT 1 FROM structured_content_objects WHERE object_id=%(body_id)s)) RETURNING brane_id)",
            )
        )
        expected["body_ref"] = 1
    if turn is not None:
        sql, bindings = turn.projection_sql(
            writer.dialect, values[-1 if turn.handoff is None else -2][0]
        )
        params.update(bindings)
        ctes.append("written_turn AS (" + sql + " RETURNING turn_id)")
        expected["turn"] = 1
        if turn.handoff is not None:
            sql, bindings = turn.handoff.projection_sql(writer.dialect, values[-1][0])
            params.update(bindings)
            ctes.append("written_handoff AS (" + sql + " RETURNING input_id)")
            expected["handoff"] = 1
        if turn.reservation is not None:
            sql, bindings, _ = turn.reservation.sql(turn.columns["turn_id"], values[-2][0])
            params.update(bindings)
            ctes.append("written_reservation AS (" + sql + " RETURNING idempotency_key)")
            expected["reservation"] = 1
    if pending_input is not None:
        from branespace.data_layer.common.agent_custody.inputs.transitions import (
            input_publication_sql,
        )

        sql, binds = input_publication_sql(writer, pending_input, values[0][0])
        params.update(binds)
        ctes.append("written_input AS (" + sql + " RETURNING input_id)")
        expected["input"] = 1
    if route is not None:
        sql, binds = route.sql(writer.dialect, values[0][0])
        params.update(binds)
        ctes.append("written_route AS (" + sql + " RETURNING attempt_id)")
        expected["route"] = 1
    if notice is not None:
        notice.add_postgres(ctes, params, expected, values[0][0])
    if model_move is not None:
        sql, bindings = model_move.transition_sql(writer.dialect)
        params.update(bindings)
        ctes.append(
            "written_model_move AS ("
            + sql
            + " AND EXISTS (SELECT 1 FROM written_relation_participants) "
            "RETURNING id)"
        )
        ctes.append(
            "written_move_event AS (INSERT INTO events(id,event_type,actor_id,source,payload_json) "
            "SELECT id,event_type,actor_id,source,payload_json FROM graph_facts "
            "WHERE ordinal=%(move_event_ordinal)s "
            "AND EXISTS (SELECT 1 FROM written_model_move) RETURNING id)"
        )
        expected.update(events=len(values) - 1, model_move=1, move_event=1)
    counts = ",".join(f"(SELECT COUNT(*) FROM written_{kind}) AS {kind}" for kind in expected)
    actual = _graph_rows(writer, "WITH " + ",".join(ctes) + " SELECT " + counts, params)
    if len(actual) != 1 or any(actual[0][key] != size for key, size in expected.items()):
        raise TransactionScopeError("Ordered graph projection is incomplete.")


def _server_graph(
    writer,
    values,
    tables,
    body=None,
    turn=None,
    pending_input=None,
    *,
    route=None,
    notice=None,
    model_move=None,
):
    statements, params, clobs = ordered_server_statements(writer, values)
    statements = list(statements)
    move_event = statements.pop() if model_move is not None else None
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
    if body is not None:
        from .write import _graph_bind

        def b(name):
            return _graph_bind(writer, name)

        objects = _graph_table(writer, "structured_content_objects")
        refs = _graph_table(writer, "structured_content_references")
        dual = " FROM dual" if writer.dialect == "oracle" else ""
        params.update(body.parameters())
        statements.extend(
            (
                f"INSERT INTO {objects}(object_id,size_bytes,payload_text) SELECT "
                f"{b('body_id')},{b('body_size')},{b('body_text')}{dual} WHERE NOT EXISTS "
                f"(SELECT 1 FROM {objects} WHERE object_id={b('body_id')});",
                f"INSERT INTO {refs}(brane_id,object_id,schema_id) "
                f"VALUES ({b('body_brane')},{b('body_id')},{b('body_schema')});",
            )
        )
        clobs = (*clobs, "body_text")
    if turn is not None:
        sql, bindings = turn.projection_sql(
            writer.dialect, values[-1 if turn.handoff is None else -2][0]
        )
        params.update(bindings)
        statements.append(sql + ";")
        if turn.handoff is not None:
            sql, bindings = turn.handoff.projection_sql(writer.dialect, values[-1][0])
            params.update(bindings)
            statements.append(sql + ";")
            statements.append(
                "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Input changed'); END IF;"
                if writer.dialect == "oracle"
                else "IF @@ROWCOUNT<>1 THROW 50001,'Input changed',1;"
            )
        if turn.reservation is not None:
            sql, bindings, receipt_clobs = turn.reservation.sql(
                turn.columns["turn_id"], values[-2][0]
            )
            params.update(bindings)
            clobs = (*clobs, *receipt_clobs)
            statements.append(sql + ";")
            statements.append(
                "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Reservation changed'); END IF;"
                if writer.dialect == "oracle"
                else "IF @@ROWCOUNT<>1 THROW 50001,'Reservation changed',1;"
            )
    if pending_input is not None:
        from branespace.data_layer.common.agent_custody.inputs.transitions import (
            input_publication_sql,
        )

        sql, binds = input_publication_sql(writer, pending_input, values[0][0])
        params.update(binds)
        statements.append(sql + ";")
    if notice is not None:
        notice_sql, bindings, notice_clobs = notice.server_statements(writer.dialect, values[0][0])
        statements.extend(notice_sql)
        params.update(bindings)
        clobs = (*clobs, *notice_clobs)
    if route is not None:
        sql, binds = route.sql(writer.dialect, values[0][0])
        params.update(binds)
        clobs = (*clobs, "route_payload")
        statements.append(sql + ";")
        statements.append(
            "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Routing attempt changed'); END IF;"
            if writer.dialect == "oracle"
            else "IF @@ROWCOUNT<>1 THROW 50001,'Routing attempt changed',1;"
        )
    if model_move is not None:
        sql, bindings = model_move.transition_sql(writer.dialect)
        params.update(bindings)
        statements.extend(
            (
                sql + ";",
                "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Model Move changed'); END IF;"
                if writer.dialect == "oracle"
                else "IF @@ROWCOUNT<>1 THROW 50001,'Model Move changed',1;",
                move_event,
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


def _turn_and_graph_receipts(writer, graph_part, names, turn, graph_bound):
    from branespace.data_layer.common.transactions.admission import writer_receipt_records
    from branespace.data_layer.common.transactions.fact_readers import installed_fact_components
    from branespace.data_layer.common.transactions.query_parts import statement

    components = installed_fact_components(writer.dialect)
    parts = (graph_part, *turn.receipt_parts)
    if turn.reservation is not None:
        parts += (turn.reservation.rows.part(),)
    bound = graph_bound + 128 + int(turn.reservation is not None)
    rows = (
        writer_receipt_records(writer.transactions._storage_phase, components, parts, bound)
        if turn.previous is not None or turn.reservation is not None
        else NotImplemented
    )
    if rows is NotImplemented:
        query, parameters = statement(
            parts, dialect=writer.dialect, maximum_rows=bound, independent_owners=True
        )
        rows = components.read(writer.connection, query, parameters)
    if turn.reservation is not None:
        kept = [row for row in rows if row["record_role"] == "idempotency_receipt"]
        turn.reservation.confirmed = turn.reservation.rows.decode(kept)
        rows = tuple(row for row in rows if row["record_role"] != "idempotency_receipt")
    graph_rows, turn_rows = [], []
    for row in rows:
        if row["record_role"] == "command_receipt":
            graph_rows.append({name: row["command_" + name] for name in names})
        else:
            turn_rows.append(row)
    graph_rows.sort(key=lambda row: row["selector_index"])
    return graph_rows, turn_rows


def _receipt(
    writer,
    expected,
    values,
    nodes,
    links,
    owners,
    body=None,
    pending_input=None,
    input_index=0,
    *,
    confirm_writer=False,
    turn=None,
    command_capture=None,
    notice=None,
    model_move=None,
):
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
    body_joins = ""
    if body is not None:
        from .write import _graph_bind

        bound = _graph_bind(writer, "body_limit")
        length = {
            "sqlite": "length",
            "postgresql": "length",
            "mysql": "CHAR_LENGTH",
            "sqlserver": "DATALENGTH",
            "oracle": "DBMS_LOB.GETLENGTH",
        }[writer.dialect]
        params.update(
            body_id=body.stored.object_id.value,
            body_brane=body.brane_id,
            body_limit=body.stored.size_bytes * (2 if writer.dialect == "sqlserver" else 1),
        )
        fields += [
            "bo.size_bytes AS body_size",
            "br.schema_id AS body_schema",
            f"CASE WHEN {length}(bo.payload_text)<={bound} THEN bo.payload_text END AS body_text",
        ]
        body_joins = (
            f" LEFT JOIN {table('structured_content_objects')} bo ON s.selector_index=0 AND "
            f"bo.object_id={_graph_bind(writer, 'body_id')} "
            f"LEFT JOIN {table('structured_content_references')} br ON br.object_id=bo.object_id AND "
            f"br.brane_id={_graph_bind(writer, 'body_brane')} "
        )
    if pending_input is not None:
        from branespace.data_layer.common.agent_custody.inputs.transitions import input_column

        from .write import _graph_bind

        params["projected_input"] = pending_input.input_id
        fields.extend(
            "ip." + input_column(writer.dialect, name) + " AS input_" + name
            for name in pending_input.payload()
        )
        body_joins += (
            f" LEFT JOIN {table('conversation_pending_inputs')} ip ON "
            f"ip.input_id={_graph_bind(writer, 'projected_input')} AND ip.latest_event_id=e.id"
        )
    if notice is not None:
        notice_fields, joins, binds = notice.receipt_fields(writer.dialect)
        fields.extend(notice_fields)
        body_joins += joins
        params.update(binds)
    if model_move is not None:
        move_fields, joins, binds = model_move.receipt_fields(writer.dialect)
        fields.extend(move_fields)
        body_joins += joins
        params.update(binds)
    sources = [source]
    if command_capture is not None:
        from branespace.data_layer.common.agent_custody.inputs.command_rowsets import (
            _command_row_parts,
            command_parameters,
        )

        ctes, columns = _command_row_parts(writer.dialect)
        sources.extend(ctes)
        params.update(command_parameters(command_capture.brane_id, command_capture.object_id))
        fields.extend(
            "CASE WHEN s.selector_index=0 THEN " + expression + " END AS cmd_" + name
            for name, expression in columns
        )
    query = (
        "SELECT s.selector_index,e.*,"
        + ",".join(fields)
        + ","
        + members
        + f" AS member_rows FROM rel_set_graph_receipts s JOIN {table('events')} e ON e.id=s.event_id "
        f"LEFT JOIN {table('branes')} b ON b.id=s.brane_id LEFT JOIN {table('relations')} r ON r.id=s.edge_id "
        f"LEFT JOIN {table('resource_ownerships')} o ON o.resource_id=s.resource_id" + body_joins
    )
    rows = NotImplemented
    if confirm_writer or turn is not None:
        from branespace.data_layer.common.transactions.admission import (
            command_receipt_part,
            final_command_rows,
        )

        names = (
            "selector_index",
            "id",
            "sequence",
            "event_type",
            "actor_id",
            "source",
            "payload_json",
            "created_at",
            *(field.rsplit(" AS ", 1)[1] for field in fields),
            "member_rows",
        )
        if turn is not None:
            part = command_receipt_part((source,), query, names, "id", "selector_index", params)
            rows, turn_rows = _turn_and_graph_receipts(writer, part, names, turn, len(plan))
        else:
            rows = final_command_rows(
                writer,
                ctes=sources,
                query=query,
                names=names,
                key="id",
                position="selector_index",
                parameters=params,
                bound=len(plan),
            )
    if rows is NotImplemented:
        rows = _graph_rows(
            writer, "WITH " + ",".join(sources) + " " + query + " ORDER BY s.selector_index", params
        )
    if len(rows) != len(plan):
        raise TransactionScopeError("Ordered graph receipts are incomplete.")
    if notice is not None:
        notice.require_receipt(rows[0], dialect=writer.dialect)
    if model_move is not None:
        model_move.check_receipt(rows, writer.dialect)
    if body is not None:
        row = rows[0]
        if (
            row["body_schema"] != body.schema_id
            or row["body_size"] != body.stored.size_bytes
            or verified_structured_content(
                body.stored.object_id, row["body_size"], row["body_text"]
            )
            != body.text.encode("utf-8")
        ):
            raise ObjectStoreIntegrityError("Message graph content differs from its publication.")
    if pending_input is not None:
        row = next(row for row, (i, *_) in zip(rows, plan, strict=True) if i == input_index)
        if any(row["input_" + name] != value for name, value in pending_input.payload().items()):
            raise TransactionScopeError("Queued input projection differs from its written event.")
    if command_capture is not None:
        command_capture.rows = {name: rows[0]["cmd_" + name] for name, _ in columns}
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
    receipt = tuple(actual), branes, relations
    return receipt if turn is None else (*receipt, turn_rows)


def original_graph_command():
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    return all(command_implementations_current(bindings) for bindings in _BINDINGS)


_BINDINGS = tuple(
    capture_command_implementations(ns)
    for ns in (
        globals(),
        vars(ordered_events),
        vars(rowsets),
        vars(write),
    )
)
