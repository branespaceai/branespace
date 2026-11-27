"""Native allocation and conditional settlement of one Job, Run and first Move."""

import json
from uuid import uuid4

from branespace.data_layer.common.agent_custody.graph_sets.events import ordered_server_statements
from branespace.data_layer.common.agent_custody.graph_sets.selections import job_type_key
from branespace.data_layer.common.agent_custody.graph_sets.write import _graph_rows, _value_rows
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_NOW = {
    "postgresql": """to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')""",
    "oracle": """TO_CHAR(SYSTIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.FF3"Z"')""",
    "sqlserver": "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'",
}


def _json(value):
    return json.dumps(
        to_json_compatible(value),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def allocate(
    writer, *, job_type, job_payload, move_type=None, move_payload=None, parent_ids=None, start=None
):
    values = dict(job_type=job_type, job_payload=_json(job_payload))
    if parent_ids is None:
        values.update(move_type=move_type, move_payload=_json(move_payload))
    # Reserve space for the six fixed event envelopes and their generated IDs.
    if len(_json(values)) > 252 * 1024:
        return None
    identities = (
        (start[0] if start is not None else tuple(str(uuid4()) for _ in range(3)))
        if parent_ids is None
        else parent_ids
    )
    keys = ("job_id", "run_id", "move_id") if parent_ids is None else ("job_id", "run_id")
    values.update(zip(keys, identities, strict=True))
    if writer.dialect in {"sqlite", "mysql"}:
        if writer.dialect == "mysql":
            values["job_type_key"] = job_type_key(job_type).hex()
        if start is None:
            _document_command(writer, "allocate", values, parents=parent_ids is not None)
        else:
            document = dict(values, events=[list(event) for event in start[1]], **_opening_states())
            if writer.dialect == "sqlite":
                _document_command(writer, "initialize", document)
            else:
                from branespace.data_layer.mysql.database.statements import execute

                execute(writer.connection, "CALL core_start_single_move(%s)", (_json(document),))
        return identities
    native = _Native(writer.dialect)
    b, t = native.bind, native.table
    job_columns = ["id", "job_type", "state", "payload_json"]
    job_bindings = [b("job_id"), b("job_type"), "'queued'", b("job_payload")]
    if writer.dialect in {"oracle", "sqlserver"}:
        values["job_type_key"] = job_type_key(job_type)
        job_columns.append("job_type_key")
        job_bindings.append(b("job_type_key"))
    job = f"INSERT INTO {t('jobs')} ({','.join(job_columns)}) VALUES ({','.join(job_bindings)})"
    run = f"INSERT INTO {t('runs')} (id,job_id,state) "
    move = f"INSERT INTO {t('moves')} (id,run_id,sequence,move_type,state,payload_json) "
    if writer.dialect == "postgresql":
        query = (
            f"WITH j AS ({job} RETURNING id)"
            + ("," if parent_ids is None else " ")
            + ("r AS (" if parent_ids is None else "")
            + run
            + f"SELECT {b('run_id')},id,'queued' FROM j RETURNING id"
        )
        if parent_ids is None:
            query += (
                ") " + move + f"SELECT {b('move_id')},id,1,{b('move_type')},'pending',"
                f"{b('move_payload')} FROM r RETURNING id"
            )
        rows = _graph_rows(writer, query, values)
        if len(rows) != 1 or rows[0]["id"] != identities[-1]:
            raise TransactionScopeError("Runtime allocation has no unique receipt.")
        if start is not None:
            # The following statement sees the newly inserted parents on PostgreSQL.
            _advance_selected(
                writer,
                ("job", "run", "move"),
                dict(zip(keys, identities, strict=True), **_opening_states()),
                start[1],
                opening=True,
            )
    else:
        mutations = [job, run + f"VALUES ({b('run_id')},{b('job_id')},'queued')"]
        clobs = ["job_payload"]
        if parent_ids is None:
            mutations.append(
                move + f"VALUES ({b('move_id')},{b('run_id')},1,{b('move_type')},"
                f"'pending',{b('move_payload')})"
            )
            clobs.append("move_payload")
        if start is None:
            _server_batch(writer, mutations, values, clobs=tuple(clobs))
        else:
            _advance_selected(
                writer,
                ("job", "run", "move"),
                values | _opening_states(),
                start[1],
                opening=True,
                preceding=mutations,
                payloads=clobs,
            )
    return identities


def _opening_states():
    return dict(prior_job="queued", prior_run="queued", prior_move="pending", target="running")


def advance(writer, before, target, events, *, opening):
    values = {kind + "_id": record.id for kind, record in before}
    values.update({"prior_" + kind: record.state.value for kind, record in before})
    values["target"] = target
    _advance_selected(writer, tuple(kind for kind, _ in before), values, events, opening=opening)


def _advance_selected(writer, order, values, events, *, opening, preceding=(), payloads=()):
    phase = "start" if opening else "finish"
    if writer.dialect in {"sqlite", "mysql"}:
        _document_command(
            writer,
            phase,
            dict(values, events=[list(event) for event in events]),
            parents=len(order) == 2,
        )
        return
    native = _Native(writer.dialect)
    b, t = native.bind, native.table
    if not opening:
        order = order[::-1]
    updates = []
    for kind in order:
        update = (
            f"UPDATE {t(kind + 's')} SET state={b('target')},updated_at={_NOW[writer.dialect]} "
            f"WHERE id={b(kind + '_id')} AND state={b('prior_' + kind)}"
        )
        if kind == "run":
            update += f" AND job_id={b('job_id')}"
        if kind == "move":
            update += f" AND run_id={b('run_id')}"
        updates.append(update)
    if writer.dialect == "postgresql":
        ctes, previous = [], None
        for kind, update in zip(order, updates, strict=True):
            if previous is not None:
                update += f" AND EXISTS (SELECT 1 FROM changed_{previous})"
            ctes.append(f"changed_{kind} AS ({update} RETURNING id)")
            previous = kind
        fields = ("ordinal", "id", "event_type", "actor_id", "source", "payload_json")
        source, bindings = _value_rows(
            writer, "evt", fields, [(i, *row) for i, row in enumerate(events)]
        )
        ctes.append("wanted(" + ",".join(fields) + ") AS (" + source + ")")
        columns = ",".join(fields[1:])
        result = _graph_rows(
            writer,
            "WITH " + ",".join(ctes) + f" INSERT INTO events ({columns}) "
            f"SELECT {columns} FROM wanted WHERE EXISTS (SELECT 1 FROM changed_{order[-1]}) "
            "ORDER BY ordinal RETURNING id",
            dict(values, **bindings),
        )
        if len(result) != len(events) or {row["id"] for row in result} != {
            row[0] for row in events
        }:
            raise TransactionScopeError("Runtime lifecycle lost a conditional transition.")
    else:
        statements, binds, clobs = ordered_server_statements(writer, events)
        _server_batch(
            writer,
            [*preceding, *updates],
            dict(values, **binds),
            following=statements,
            clobs=(*payloads, *clobs),
        )


def _document_command(writer, action, document, *, parents=False):
    encoded = _json(document)
    if writer.dialect == "sqlite":
        command = "sequential_parent_commands" if parents else "single_move_commands"
        writer.connection.execute(
            f"INSERT INTO {command}(action,command) VALUES (?,?)", (action, encoded)
        ).close()
    else:
        from branespace.data_layer.mysql.database.statements import execute

        routine = "core_sequential_parents" if parents else "core_single_move"
        execute(writer.connection, f"CALL {routine}(%s,%s)", (action, encoded))


def _server_batch(writer, mutations, values, *, following=(), clobs=()):
    if writer.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import execute

        check = "; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Runtime lifecycle changed'); END IF;"
        execute(
            writer.connection,
            "BEGIN "
            + " ".join(op + check for op in mutations)
            + " "
            + " ".join(following)
            + " END;",
            values,
            clob_parameters=clobs,
        )
    else:
        check = "; IF @@ROWCOUNT<>1 THROW 50001,'Runtime lifecycle changed',1;"
        rows = _graph_rows(
            writer,
            " ".join(op + check for op in mutations)
            + " "
            + " ".join(following)
            + " SELECT 1 AS complete",
            values,
        )
        if len(rows) != 1 or rows[0]["complete"] != 1:
            raise TransactionScopeError("Runtime lifecycle write is unconfirmed.")


def read_receipt(writer, identities, *, events=(), expected=(), closing=None, returned_events=None):
    from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS
    from branespace.data_layer.common.agent_custody.graph_sets.write import checked_event_receipt
    from branespace.kernel.domain.extensions.runtime import Job, Move, Run

    native = _Native(writer.dialect)
    table, bind = native.table, native.bind
    kinds = (("job", "j", Job), ("run", "r", Run), ("move", "m", Move))[: len(identities)]
    params = dict(zip((kind for kind, _, _ in kinds), identities, strict=True))
    cols = [
        f"{alias}.{field} AS {kind}_{field}" for kind, alias, _ in kinds for field in _FIELDS[kind]
    ]
    sql = f" FROM {table('jobs')} j JOIN {table('runs')} r ON r.job_id=j.id "
    if len(kinds) == 3:
        sql += f"JOIN {table('moves')} m ON m.run_id=r.id "
    if events:
        params.update({f"event{i}": event[0] for i, event in enumerate(events)})
        slots = ",".join(bind(f"event{i}") for i in range(len(events)))
        sql += f"JOIN {table('events')} e ON e.id IN ({slots}) "
        cols += [
            "e.id AS receipt_id",
            "e.sequence AS event_sequence",
            "e.event_type",
            "e.actor_id",
            "e.source",
            "e.payload_json",
            "e.created_at AS event_created_at",
        ]
    sql += " WHERE " + " AND ".join(f"{alias}.id={bind(kind)}" for kind, alias, _ in kinds)
    query = "SELECT " + ",".join(cols) + sql
    rows = NotImplemented
    if events:
        from branespace.data_layer.common.transactions.admission import (
            command_receipt_part,
            final_command_rows,
        )

        names = tuple(col.rsplit(" AS ", 1)[-1].removeprefix("e.") for col in cols)
        if closing is not None:
            from branespace.data_layer.common.agent_custody.terminal.validation import (
                closing_command_rows,
            )

            part = command_receipt_part((), query, names, "receipt_id", "event_sequence", params)
            rows = closing_command_rows(writer, closing, part, names, len(events))
        if rows is NotImplemented:
            rows = final_command_rows(
                writer,
                ctes=(),
                query=query,
                names=names,
                key="receipt_id",
                position="event_sequence",
                parameters=params,
                bound=len(events),
            )
    if rows is NotImplemented:
        rows = _graph_rows(writer, query + (" ORDER BY e.sequence" if events else ""), params)
    if len(rows) != max(1, len(events)):
        raise TransactionScopeError("Runtime command rows are incomplete.")
    if events:
        sequence = 0
        for row, value, fields in zip(rows, events, expected, strict=True):
            if row["receipt_id"] != value[0]:
                raise TransactionScopeError("Runtime event order differs from its command.")
            event = checked_event_receipt(row, value[0], fields, sequence)
            sequence = event.sequence
            if returned_events is not None:
                returned_events.append(event)
    records = []
    for name, _, domain in kinds:
        record = {key: rows[0][name + "_" + key] for key in _FIELDS[name]}
        if "payload_json" in record:
            record["payload"] = json.loads(record.pop("payload_json"))
        records.append(domain(**record))
    return tuple(records)
