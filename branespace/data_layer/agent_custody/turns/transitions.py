"""Append a personal turn's canonical transition and update its exact revision together."""

import json
import sqlite3
from dataclasses import replace
from importlib import import_module

from branespace.data_layer.agent_custody.context_currentness.parts import EVENT_FIELDS
from branespace.data_layer.agent_custody.graph_sets.ordered_events import (
    _ordered_values,
    original_event_store,
)
from branespace.data_layer.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter, _parts
from branespace.data_layer.transactions.atomic import operation_fragment
from branespace.data_layer.transactions.fact_readers import (
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.transactions.phase import owned_storage_phase, repository_write
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def append_transition(
    personal, events, previous, fields, timestamp, *, reason, principal_scope, allowed_profiles, scope
):
    reader = personal._read_adapter
    phase = owned_storage_phase(personal._transactions, scope)
    if (type(previous) is not AgentSessionTurnRecord or previous.attachments or previous.command_origin != "local.http"
            or type(reader) is not PersonalTurnReadAdapter or phase is None or scope is None
            or phase.session.personal_turns is not personal or events is not phase.session.events
            or not reader._current_readers(personal, phase.observation.history)):
        return NotImplemented
    writer = RelationProjectionWriter(personal._connection, personal._transactions, reader.dialect)
    components = installed_fact_components(reader.dialect)
    if not original_event_store(writer, events) or not fixed_fact_program(components):
        return NotImplemented
    changes = _changes(previous, fields, timestamp, reason)
    if changes is None:
        return NotImplemented
    allowed = {(kind, AGENT_SESSION_TURN_EVENT_SOURCE) for kind in (
        AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE, AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE)}
    values = _ordered_values(reader.dialect, (fields,), allowed)
    if values is None:
        return NotImplemented
    with personal._snapshot(principal_scope, allowed_profiles, scope) as history:
        current = personal._require_selected(
            personal._read(previous.turn_id, principal_scope, history), allowed_profiles
        )
        if current != previous or previous.accepted_event_sequence <= (history.transition_sequence or 0):
            raise AgentSessionTurnValidationError("Personal turn changed before its transition.")
        with (
            repository_write(personal, scope, prompt_unchanged=("catalog", "authorization")),
            operation_fragment(personal._transactions, personal._atomic_projection),
        ):
            _write(writer, values[0], previous, changes)
            return _receipt(personal, previous, fields, values[0][0], changes, principal_scope, history, components)


def _changes(previous, fields, timestamp, reason):
    payload = fields["payload"]
    if (fields["source"] != AGENT_SESSION_TURN_EVENT_SOURCE or payload.get("turn_id") != previous.turn_id
            or payload.get("conversation_id") != previous.conversation_id
            or payload.get("previous_revision") != previous.revision):
        return None
    timestamp = validate_timestamp(timestamp)
    if (
        fields["event_type"] == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
        and previous.state is AgentSessionTurnState.QUEUED
    ):
        return dict(state=AgentSessionTurnState.RUNNING, updated_at=timestamp, started_at=timestamp,
                    claimed_generation_id=validate_uuid("generation_id", payload["generation_id"]),
                    reason_code="dispatch_started", reason="Core started durable turn execution.")
    if (
        fields["event_type"] == AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE
        and previous.state is AgentSessionTurnState.RUNNING
        and type(reason) is str
        and not payload.get("output_artifacts")
    ):
        names = (
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "output_message_id",
            "output_content_object_id",
        )
        return dict(state=AgentSessionTurnState.COMPLETED, updated_at=timestamp, terminal_at=timestamp,
                    reason_code="completed", reason=reason, **{name: payload[name] for name in names})
    return None


def _write(writer, event, previous, changes):
    dialect, connection = writer.dialect, writer.connection
    event_id, kind, actor, source, payload = event
    changes = to_json_compatible(changes)
    if dialect in ("sqlite", "mysql"):
        command = json.dumps(changes, ensure_ascii=True, separators=(",", ":"))
        values = (event_id, kind, actor, source, payload, previous.latest_event_id, previous.state.value, command)
        if dialect == "sqlite":
            try:
                connection.execute("INSERT INTO personal_turn_transitions "
                    "(event_id,event_type,actor_id,source,payload,previous_event,previous_state,projection) "
                    "VALUES (?,?,?,?,?,?,?,?)", values).close()
            except sqlite3.IntegrityError as error:
                if str(error) == "personal turn changed":
                    raise AgentSessionTurnValidationError("Personal turn changed before its transition.") from error
                raise
            return
        from branespace.data_layer.mysql.database.statements import row

        result = row(connection, "CALL core_transition_personal_turn(%s,%s,%s,%s,%s,%s,%s,%s)", values)
        affected = result["affected"] if result is not None else None
    else:
        native = _Native(dialect)
        bind, table = native.bind, native.table
        parameters = dict(eid=event_id, ekind=kind, actor=actor, source=source, payload=payload,
                          tid=previous.turn_id, rev=previous.revision, prev=previous.latest_event_id,
                          oldstate=previous.state.value)
        parameters.update(("next_" + k, v) for k, v in changes.items())
        insert = f"INSERT INTO {table('events')} (id,event_type,actor_id,source,payload_json)"
        event_values = " VALUES (" + ",".join(bind(k) for k in ("eid", "ekind", "actor", "source", "payload")) + ")"
        update = (f"UPDATE {table('conversation_agent_turns')} SET revision=revision+1,latest_event_id={bind('eid')},"
                  + ",".join(k + "=" + bind("next_" + k) for k in changes) + ", latest_event_sequence=")
        predicate = (f" WHERE turn_id={bind('tid')} AND revision={bind('rev')} AND state={bind('oldstate')}"
                     f" AND latest_event_id={bind('prev')}")
        if dialect == "postgresql":
            sql = ("WITH new_event AS (" + insert + event_values + " RETURNING sequence) " + update
                   + "(SELECT sequence FROM new_event)" + predicate + " RETURNING turn_id")
            with connection.execute(sql, parameters) as cursor:
                affected = len(cursor.fetchall())
        elif dialect == "oracle":
            from branespace.data_layer.oracle.database.statements import _read_parameters

            with connection.cursor() as cursor:
                count = cursor.var(int)
                sql = (
                    "DECLARE actual_seq NUMBER; BEGIN "
                    + insert
                    + event_values
                    + " RETURNING sequence INTO actual_seq; "
                    + update
                    + "actual_seq"
                    + predicate
                    + "; :affected := SQL%ROWCOUNT; END;"
                )
                cursor.execute(sql, dict(_read_parameters(connection, parameters, ("payload",)), affected=count))
                affected = count.getvalue()
        else:
            sql = ("DECLARE @new_event TABLE (seq BIGINT); " + insert + " OUTPUT INSERTED.sequence INTO @new_event"
                   + event_values + "; " + update + "(SELECT seq FROM @new_event)" + predicate
                   + "; SELECT @@ROWCOUNT AS affected;")
            result = import_module("branespace.data_layer.sqlserver.database.statements").row(
                connection, sql, parameters
            )
            affected = result["affected"] if result else None
    if affected != 1:
        raise AgentSessionTurnValidationError("Personal turn changed before its transition.")


def read_turn_event_receipt(personal, turn_id, conversation_id, fields, event_id, principal, history, components):
    reader = personal._read_adapter
    parts = _parts(turn_id, None, dialect=reader.dialect, ownership_columns=reader.ownership._FACT_COLUMNS,
                   include_ownership=True, new_conversation=conversation_id)
    sql, parameters = statement((components.identity_parts(), *parts), dialect=reader.dialect,
                                maximum_rows=128, independent_owners=True)
    rows = components.read(personal._connection, sql, parameters)
    require_local_scope(
        components.identity_decode(tuple(row for row in rows if row["record_role"].startswith("identity_"))), principal
    )
    result = reader._decode(personal, rows, principal, history, None)
    head = [r for r in rows if r["record_role"] == "ctx_lifecycle" and r["ctx_event_id"] == event_id]
    if len(head) != 1 or type(result) is not AgentSessionTurnRecord:
        raise TransactionScopeError("Personal turn receipt lacks its canonical transition.")
    event = event_decoder(reader.dialect)({name: head[0]["ctx_event_" + name] for name in EVENT_FIELDS})
    if (event.event_type != fields["event_type"] or event.source != fields["source"]
            or event.actor_id != fields["actor_id"] or event.payload != fields["payload"]):
        raise TransactionScopeError("Personal turn receipt differs from its canonical event.")
    return result, event


def _receipt(personal, previous, fields, event_id, changes, principal, history, components):
    result, event = read_turn_event_receipt(
        personal, previous.turn_id, previous.conversation_id, fields, event_id, principal, history, components,
    )
    expected = replace(previous, **changes, revision=previous.revision + 1,
                       latest_event_id=event_id, latest_event_sequence=event.sequence)
    if result != expected or event.sequence <= previous.latest_event_sequence:
        raise TransactionScopeError("Personal turn receipt differs from the requested transition.")
    return result
