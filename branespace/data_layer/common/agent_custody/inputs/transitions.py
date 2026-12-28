"""Write the canonical input advance, its expected revision and an optional first turn link."""

import sqlite3
from importlib import import_module

from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _ordered_values,
    original_event_store,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.agent_custody.inputs.personal_reads import next_control
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions import operation_fragment
from branespace.data_layer.common.transactions.observations import prompt_domain_command
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    repository_write,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import CONTROL_EVENT
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    PendingInput,
    PendingInputConflict,
    require_pending_input_content,
    require_personal_input_change,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def input_column(dialect, name):
    return '"' + name.upper() + '"' if dialect == "oracle" else name


def input_publication_sql(writer, record, event_id):
    native = _Native(writer.dialect)
    values = dict(record.payload(), latest_event_id=event_id)
    arguments = ",".join(native.bind("pi_" + key) for key in values)
    columns = ",".join(input_column(writer.dialect, key) for key in values)
    # PostgreSQL's CTEs share one snapshot. Depend on the preceding body-reference
    # INSERT explicitly so every FK is satisfied even when the body already existed.
    if writer.dialect == "postgresql":
        source = (
            f"SELECT {arguments} FROM written_body_ref WHERE brane_id={native.bind('pi_input_id')}"
        )
    else:
        source = f"VALUES ({arguments})"
    return (
        f"INSERT INTO {native.table('conversation_pending_inputs')} ({columns}) {source}",
        {"pi_" + k: v for k, v in values.items()},
    )


def write_input_publication(writer, arguments):
    if writer.dialect == "sqlite":
        writer.connection.execute(
            "INSERT INTO pending_input_publications VALUES (?,?,?,?,?,?,?,?,?)", arguments
        ).close()
    else:
        from branespace.data_layer.mysql.database.statements import execute

        execute(
            writer.connection,
            "CALL core_publish_pending_input(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            arguments,
        )


def prepare_state_write(store, record, previous, content, preserved):
    if (
        not preserved
        or content is not None
        or previous is None
        or previous.command_object_id != record.command_object_id
        or previous.position != record.position
        or not store._input_reads.eligible(store)
    ):
        return None
    if previous.turn_id != record.turn_id and (
        previous.turn_id is not None
        or record.turn_id is None
        or record.mode != "queue"
        or not store._input_reads.group_creation_links(store)
    ):
        return None
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not store._scope
        or phase.session.events is not store._events
    ):
        return None
    writer = RelationProjectionWriter(
        store._connection, store._transactions, store._input_reads.dialect
    )
    if not original_event_store(writer, store._events):
        return None
    fields = dict(
        event_type=INPUT_EVENT,
        source=INPUT_SOURCE,
        actor_id="local.node.operator",
        payload=record.payload(),
    )
    values = _ordered_values(writer.dialect, (fields,), {(INPUT_EVENT, INPUT_SOURCE)})
    return values[0] if values is not None else None


def write_state(store, record, previous, event):
    dialect, connection = store._input_reads.dialect, store._connection
    identity, _kind, _actor, _source, payload = event
    link = (
        store._relation_fields(record.input_id, "turn", record.turn_id, identity)
        if record.turn_id != previous.turn_id
        else None
    )
    if dialect == "sqlite":
        try:
            if link:
                values = identity, previous.state, payload, _link_document(link)
                connection.execute(
                    "INSERT INTO pending_input_handoffs(event_id,previous_state,payload,link) "
                    "VALUES (?,?,?,?)",
                    values,
                ).close()
            else:
                connection.execute(
                    "INSERT INTO pending_input_transitions(event_id,previous_state,payload) "
                    "VALUES (?,?,?)",
                    (identity, previous.state, payload),
                ).close()
        except sqlite3.IntegrityError as error:
            if str(error) == "personal input changed":
                raise PendingInputConflict(
                    "Personal input changed. Refresh before editing."
                ) from error
            raise
        return
    store._transactions.require_writable(connection)
    native = _Native(dialect)
    if dialect == "mysql":
        from branespace.data_layer.mysql.database.statements import row

        if link:
            result = row(
                connection,
                "CALL core_link_personal_input(%s,%s,%s,%s)",
                (identity, previous.state, payload, _link_document(link)),
            )
        else:
            result = row(
                connection,
                "CALL core_advance_personal_input(%s,%s,%s)",
                (identity, previous.state, payload),
            )
        affected = result["affected"] if result is not None else None
    else:
        b = native.bind
        parameters = dict(
            eid=identity,
            payload=payload,
            state=record.state,
            reason=record.reason,
            old=previous.state,
            revision=previous.revision,
            identity=record.input_id,
        )
        insert = (
            f"INSERT INTO {native.table('events')} (id,event_type,actor_id,source,payload_json) VALUES "
            f"({b('eid')},'kernel.conversation_inputs.updated','local.node.operator',"
            f"'kernel.conversation_inputs',{b('payload')})"
        )
        update = (
            f"UPDATE {native.table('conversation_pending_inputs')} SET revision=revision+1,"
            f"state={b('state')},reason={b('reason')},latest_event_id="
        )
        where = f" WHERE input_id={b('identity')} AND revision={b('revision')} AND state={b('old')}"
        if link:
            parameters.update(
                link_id=link["relation_id"],
                relation_type=link["relation_type"],
                turn_id=record.turn_id,
            )
            where = f",turn_id={b('turn_id')}" + where + " AND turn_id IS NULL"
            header = (
                f"INSERT INTO {native.table('relations')} (id,relation_type,source_event_id,"
                "weight,schema_version) "
                f"VALUES ({b('link_id')},{b('relation_type')},{b('eid')},1,1)"
            )
            members = (
                f"INSERT INTO {native.table('relation_participants')} "
                "(relation_id,position,role,target_type,target_id) "
            )
        if dialect == "postgresql":
            sql = (
                f"WITH appended AS ({insert} RETURNING id) "
                + update
                + "(SELECT id FROM appended)"
                + where
                + " RETURNING input_id"
            )
            if link:
                sql = (
                    f"WITH appended AS ({insert} RETURNING id), changed AS ("
                    + update
                    + "(SELECT id FROM appended)"
                    + where
                    + " RETURNING input_id),"
                    + f"linked AS (INSERT INTO {native.table('relations')} "
                    "(id,relation_type,source_event_id,weight,schema_version) "
                    + f"SELECT {b('link_id')},{b('relation_type')},appended.id,1,1 "
                    + "FROM appended,changed RETURNING id),"
                    + "members AS ("
                    + members
                    + f"SELECT id,1,'input','brane',{b('identity')} FROM linked "
                    + f"UNION ALL SELECT id,2,'turn','brane',{b('turn_id')} FROM linked RETURNING relation_id) "
                    + "SELECT input_id FROM changed WHERE (SELECT COUNT(*) FROM members)=2"
                )
            with connection.execute(sql, parameters) as cursor:
                affected = len(cursor.fetchall())
        elif dialect == "oracle":
            from branespace.data_layer.oracle.database.statements import _read_parameters

            with connection.cursor() as cursor:
                count = cursor.var(int)
                binds = _read_parameters(connection, parameters, ("payload", "reason"))
                graph = (
                    header
                    + "; "
                    + members
                    + f"SELECT {b('link_id')},1,'input','brane',{b('identity')} FROM dual "
                    + f"UNION ALL SELECT {b('link_id')},2,'turn','brane',{b('turn_id')} FROM dual;"
                    if link
                    else ""
                )
                cursor.execute(
                    "BEGIN "
                    + insert
                    + "; "
                    + update
                    + b("eid")
                    + where
                    + "; :changed := SQL%ROWCOUNT; "
                    + graph
                    + " END;",
                    dict(binds, changed=count),
                )
                affected = count.getvalue()
        else:
            statements = import_module("branespace.data_layer.sqlserver.database.statements")
            graph = (
                header
                + "; "
                + members
                + f"VALUES ({b('link_id')},1,'input','brane',{b('identity')}),"
                + f"({b('link_id')},2,'turn','brane',{b('turn_id')});"
                if link
                else ""
            )
            sql = (
                "DECLARE @changed int; "
                + insert
                + "; "
                + update
                + b("eid")
                + where
                + "; SET @changed=@@ROWCOUNT; "
                + graph
                + " SELECT @changed AS affected"
            )
            result = statements.rows(connection, sql, parameters)
            affected = result[0]["affected"] if len(result) == 1 else None
    if affected != 1:
        raise PendingInputConflict("Personal input changed. Refresh before editing.")


def acknowledge_state(store, record, previous, event, *, checked_turn=None):
    """Read the actual new event and projection once in the exclusive writer."""
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded

    phase = store._transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is not store._scope
        or not fixed_writer_reads_excluded(phase.session)
        or store._require().transition_event_id is not None
    ):
        # A concurrent or restored writer keeps its complete post-write proof.
        return store.get(record.input_id)
    # put() validated the previous canonical chain, content, turn and private
    # owner under this exclusion. The closed command only appended this event
    # and changed revision/state/reason/latest_event_id by compare-and-set.
    native = _Native(store._input_reads.dialect)
    fields = tuple(PendingInput.__dataclass_fields__)
    projected = [
        ('p."' + name.upper() + '"' if native.dialect == "oracle" else "p." + name)
        + " AS input_"
        + name
        for name in fields
    ]
    link = None
    extra = joined = ""
    bindings = {"eid": event[0], "input_id": record.input_id}
    if previous.turn_id != record.turn_id:
        from branespace.data_layer.common.agent_custody.inputs.personal_facts import (
            _HEADER,
            _MEMBER,
        )

        link = store._relation_fields(record.input_id, "turn", record.turn_id, event[0])
        if checked_turn is None:
            checked_turn = store.get_turn(record.turn_id)
        if (
            checked_turn is None
            or checked_turn.turn_id != record.turn_id
            or checked_turn.conversation_id != record.session_id
        ):
            raise PendingInputConflict("Personal input turn belongs to another conversation.")
        extra = "," + ",".join(
            ["r." + key + " AS link_" + key for key in _HEADER]
            + ["m." + key + " AS link_" + key for key in _MEMBER]
        )
        joined = (
            f" JOIN {native.table('relations')} r ON r.id={native.bind('link_id')} "
            f"JOIN {native.table('relation_participants')} m ON m.relation_id=r.id "
        )
        bindings["link_id"] = link["relation_id"]
    from_where = (
        f" FROM {native.table('events')} e JOIN {native.table('conversation_pending_inputs')} p "
        f"ON p.latest_event_id=e.id {joined} WHERE e.id={native.bind('eid')} "
        f"AND p.input_id={native.bind('input_id')}"
    )
    rows = NotImplemented
    if link is None and record.state in {"dispatching", "completed"}:
        from branespace.data_layer.common.transactions.admission import writer_receipt_records
        from branespace.data_layer.common.transactions.fact_readers import installed_fact_components

        # The queued claim or settlement ends in this immutable receipt. Read
        # the native writer witness with it while the mutation is still excluded.
        event_fields = (
            "sequence",
            "id",
            "event_type",
            "actor_id",
            "source",
            "payload_json",
            "created_at",
        )
        names = (*event_fields, *("input_" + name for name in fields))
        part = (
            (
                "input_receipt AS (SELECT "
                + ",".join(["e." + name for name in event_fields] + projected)
                + from_where
                + ")",
            ),
            (
                "SELECT 'input_receipt' AS record_role,id AS record_key,0 AS record_position FROM input_receipt",
            ),
            tuple("ir." + name + " AS ir_" + name for name in names),
            ("LEFT JOIN input_receipt ir ON k.record_role='input_receipt' AND ir.id=k.record_key",),
            bindings,
        )
        current = writer_receipt_records(
            phase, installed_fact_components(native.dialect), (part,), 1
        )
        if current is not NotImplemented:
            rows = tuple({name: row["ir_" + name] for name in names} for row in current)
    if rows is NotImplemented:
        rows = _read(
            store._connection,
            "SELECT e.*," + ",".join(projected) + extra + from_where,
            bindings,
            dialect=native.dialect,
            bound=2 if link else 1,
        )
    if len(rows) == (2 if link else 1):
        receipt = store._input_reads.decode(rows[0])
        if link:
            from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant

            members = tuple(
                RelationParticipant(**{key: row["link_" + key] for key in _MEMBER})
                for row in sorted(rows, key=lambda row: row["link_position"])
            )
            relation = Relation(
                **{key: rows[0]["link_" + key] for key in _HEADER}, participants=members
            )
            if (
                relation.id != link["relation_id"]
                or relation.source_event_id != receipt.id
                or relation.relation_type != link["relation_type"]
                or members != link["participants"]
                or relation.weight != 1
                or relation.schema_version != 1
                or not 0 < checked_turn.accepted_event_sequence < receipt.sequence
            ):
                raise PendingInputConflict("Personal input turn link differs from its command.")
        result = PendingInput(**{name: rows[0]["input_" + name] for name in fields})
        if (
            result == record
            and receipt.id == event[0]
            and receipt.event_type == INPUT_EVENT
            and receipt.source == INPUT_SOURCE
            and receipt.actor_id == "local.node.operator"
            and receipt.payload == record.payload()
        ):
            checked = store._input_reads.observe(
                store, ("canonical_input_set", (record.input_id,), False), lambda: ((result, True),)
            )
            if checked != ((result, True),):
                raise PendingInputConflict("Input acknowledgement differs from its current writer.")
            return result
    raise PendingInputConflict("Committed input facts differ from the requested transition.")


def _link_document(link):
    from branespace.data_layer.common.agent_custody.graph_sets.write import (
        projection_documents,
    )
    from branespace.kernel.domain.substrate.branes import RelationDraft

    draft = RelationDraft(link["relation_type"], link["participants"])
    ((document, _),) = projection_documents(
        ((link["relation_id"], link["source_event_id"], draft),), ()
    )
    return document


def set_control(store, session_id, *, expected_revision, paused, reviewed_turn_id, project):
    value = next_control(
        store,
        session_id,
        expected_revision=expected_revision,
        paused=paused,
        reviewed_turn_id=reviewed_turn_id,
    )
    with store._atomic():
        with repository_write(store, store._scope, prompt_unchanged=("catalog", "authorization")):
            event = store._events.append(
                event_type=CONTROL_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload={**value, "history_id": store._require().history_id},
            )
            project(
                store._connection,
                store._transactions,
                "conversation_input_controls",
                {
                    "session_id": session_id,
                    "revision": value["revision"],
                    "paused": int(paused),
                    "reviewed_turn_id": reviewed_turn_id,
                    "latest_event_id": event.id,
                    "history_id": store._require().history_id,
                },
                keys=("history_id", "session_id"),
            )
        return store.control(session_id)


def put(store, record, previous, content, *, capture_preserved_domains, project_input):
    store._owner(record.session_id)
    require_personal_input_change(record, previous)
    record = PendingInput(**to_json_compatible(record.payload()))
    if previous is not None:
        previous = PendingInput(**to_json_compatible(previous.payload()))
    require_pending_input_content(record, previous, content)
    if store.get(record.input_id) != previous:
        raise PendingInputConflict("Personal input changed. Refresh before editing.")
    if previous is None and len(store.list(record.session_id)) >= MAX_PENDING_INPUTS:
        raise PendingInputConflict("Personal queue is full.")
    if record.target_turn_id is not None:
        target = store.get_turn(record.target_turn_id)
        if target is None or target.conversation_id != record.session_id:
            raise PendingInputConflict("Steering target belongs to another conversation.")
    preserved = capture_preserved_domains(store)
    group_links = (
        previous is None and bool(preserved) and store._input_reads.group_creation_links(store)
    )
    state_event = prepare_state_write(store, record, previous, content, preserved)
    with operation_fragment(store._transactions, store._atomic):
        if state_event is not None:
            with repository_write(store, store._scope, prompt_unchanged=preserved):
                write_state(store, record, previous, state_event)
            return acknowledge_state(store, record, previous, state_event)
        with repository_write(store, store._scope, prompt_unchanged=preserved):
            event, graph_written, published, input_written, capture = store._append_input_graph(
                record,
                previous,
                grouped=group_links,
                content=content,
            )
        phase = store._transactions._storage_phase
        from branespace.data_layer.common.transactions.observations import (
            fixed_writer_reads_excluded,
        )

        verify_capture = input_written and fixed_writer_reads_excluded(phase.session)
        cut = phase.read_checkpoint(store._scope) if verify_capture else None
        if content is not None:
            # This exact personal envelope was detached and checked above.
            # Only its fixed content/snapshot writers inherit these domains.
            with prompt_domain_command(
                store._transactions,
                preserved=preserved,
                fragments=(store._content, store._commands, store._steering),
            ):
                if record.mode == "steer":
                    store._steering.publish(
                        brane_id=record.input_id, raw=content, scope=store._scope
                    )
                elif published is not None:
                    kwargs = {"capture": capture} if verify_capture and capture is not None else {}
                    store._commands.capture_published(
                        brane_id=record.input_id,
                        stored=published,
                        raw=content,
                        scope=store._scope,
                        **kwargs,
                    )
                else:
                    store._commands.publish(
                        brane_id=record.input_id, raw=content, scope=store._scope
                    )
        if input_written:
            # A hit in normalized command capture is read-only. An unknown
            # or newly written command takes the original current readback.
            if verify_capture and phase.read_checkpoint(store._scope) == cut:
                return record
            return store.get(record.input_id)
        with repository_write(store, store._scope, prompt_unchanged=preserved):
            if not graph_written:
                store._write_input_links(record, previous, event.id, grouped=group_links)
            project_input(store, record, previous, event)
        return store.get(record.input_id)
