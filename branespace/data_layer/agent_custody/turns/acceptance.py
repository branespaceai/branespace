"""Persist accepted identity, assigned sequence and queued turn in the same writer."""

import json
from importlib import import_module

from branespace.data_layer.agent_custody.graph_sets.ordered_events import (
    _ordered_values,
    original_event_store,
)
from branespace.data_layer.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.agent_custody.turns.personal_reads import PersonalTurnReadAdapter
from branespace.data_layer.agent_custody.turns.records import SELECTION_FIELDS
from branespace.data_layer.agent_custody.turns.transitions import read_turn_event_receipt
from branespace.data_layer.transactions.atomic import operation_fragment
from branespace.data_layer.transactions.fact_readers import (
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.transactions.phase import owned_storage_phase, repository_write
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_COLUMNS = (
    "turn_id", "conversation_id", "submitted_message_id", "submitted_content_object_id",
    *SELECTION_FIELDS, "conversation_authority_agent_provider_id",
    "conversation_authority_agent_provider_plugin_id", "execution_profile", "command_origin",
    "reason_code", "reason", "created_at", "updated_at",
)
_EVENT_COLUMNS = ("accepted_event_id", "accepted_event_sequence", "latest_event_id", "latest_event_sequence")


def append_queued_acceptance(personal, events, fields, values, *, principal_scope, allowed_profiles, scope):
    if (scope is None or type(values) is not dict or type(fields) is not dict
            or fields.get("event_type") != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
            or fields.get("source") != AGENT_SESSION_TURN_EVENT_SOURCE
            or values.get("execution_profile") != AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE
            or values["execution_profile"] not in allowed_profiles or values.get("command_origin") != "local.http"
            or values.get("web_presenter_session_id") is not None or values.get("attachments") != ()
            or values.get("attachment_egress_confirmed") is not False or values.get("revision") != 1
            or values.get("state") is not AgentSessionTurnState.QUEUED
            or type(values.get("selection")) is not AgentSessionTurnSelection):
        return NotImplemented
    phase = owned_storage_phase(personal._transactions, scope)
    reader = personal._read_adapter
    if (phase is None or type(reader) is not PersonalTurnReadAdapter or phase.session.personal_turns is not personal
            or phase.session.events is not events or not reader._current_readers(personal, phase.observation.history)):
        return NotImplemented
    history = phase.observation.history
    writer = RelationProjectionWriter(personal._connection, personal._transactions, reader.dialect)
    components = installed_fact_components(reader.dialect)
    if not fixed_fact_program(components) or not original_event_store(writer, events):
        return NotImplemented
    accepted = _ordered_values(reader.dialect, (fields,), {(AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                                                           AGENT_SESSION_TURN_EVENT_SOURCE)})
    if accepted is None:
        return NotImplemented
    selection = values["selection"]
    projected = {key: getattr(selection, key) if key in SELECTION_FIELDS else values[key] for key in _COLUMNS}
    # Remote adapters also check competing acceptances whose projection is absent.
    if reader.dialect != "sqlite" and personal._turns._active_records(values["conversation_id"], history):
        raise AgentSessionTurnValidationError("Conversation has an active turn.")
    with (
        repository_write(personal, scope, prompt_unchanged=("catalog", "authorization")),
        operation_fragment(personal._transactions, personal._atomic_projection),
    ):
        _write(writer, accepted[0], projected, history)
        result, event = read_turn_event_receipt(
            personal, values["turn_id"], values["conversation_id"], fields, accepted[0][0],
            principal_scope, history, components,
        )
        expected = AgentSessionTurnRecord(**values, accepted_event_id=event.id, accepted_event_sequence=event.sequence,
                                          latest_event_id=event.id, latest_event_sequence=event.sequence)
        if (result != expected or event.sequence <= (history.transition_sequence or 0)
                or personal._require_selected(result, allowed_profiles) != result):
            raise TransactionScopeError("Accepted turn differs from its canonical receipt.")
    if reader._share_records(personal):
        from branespace.data_layer.transactions.admission_rows import read_observed_record

        # The canonical graph above has survived its repository write boundary.
        # Every subsequent mutation or unknown callback ends this record loan.
        checked = read_observed_record(personal, participant="personal_turns",
            key=(result.turn_id, principal_scope, history, None, None, False), read=lambda: result)
        if checked != result:
            raise TransactionScopeError("Conflicting accepted turn in this writer.")
    return result


def _write(writer, event, columns, history):
    native, connection = _Native(writer.dialect), writer.connection
    eid, kind, actor, source, envelope = event
    if native.dialect in ("sqlite", "mysql"):
        args = (eid, kind, actor, source, envelope, json.dumps(columns, ensure_ascii=True, separators=(",", ":")))
        if native.dialect == "sqlite":
            connection.execute("INSERT INTO personal_turn_acceptances VALUES (?,?,?,?,?,?)", args).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(connection, "CALL core_accept_personal_turn(%s,%s,%s,%s,%s,%s,%s)", (*args, history.history_id))
        return
    bind = native.bind
    parameters = dict(columns, accept_eid=eid, accept_kind=kind, accept_actor=actor,
                      accept_source=source, accept_payload=envelope, accept_history=history.history_id)
    event_sql = (f"INSERT INTO {native.table('events')} (id,event_type,actor_id,source,payload_json) VALUES ("
                 + ",".join(bind(name) for name in ("accept_eid", "accept_kind", "accept_actor", "accept_source",
                                                    "accept_payload")) + ")")
    names = (*_COLUMNS, "history_id", "state", "revision", *_EVENT_COLUMNS)
    values = (*map(bind, _COLUMNS), bind("accept_history"), "'queued'", "1", "e.id", "e.sequence", "e.id", "e.sequence")
    prefix = (f"INSERT INTO {native.table('conversation_agent_turns')} (" + ",".join(names)
              + ") SELECT " + ",".join(values) + " FROM ")
    if native.dialect == "postgresql":
        with connection.execute(f"WITH accepted AS ({event_sql} RETURNING id,sequence) " + prefix + "accepted e",
                                parameters):
            return
    projected = prefix + native.table("events") + " e WHERE e.id=" + bind("accept_eid")
    if native.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import _read_parameters

        with connection.cursor() as cursor:
            cursor.execute("BEGIN " + event_sql + "; " + projected + "; END;",
                           _read_parameters(connection, parameters, ("accept_payload",)))
    else:
        statements = import_module("branespace.data_layer.sqlserver.database.statements")
        statements.execute(connection, event_sql + "; " + projected, parameters)
