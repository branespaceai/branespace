"""Append a personal turn's canonical transition and update its exact revision together."""

import json
import sqlite3
from dataclasses import dataclass, replace
from importlib import import_module

from branespace.data_layer.common.agent_custody.context_currentness.parts import EVENT_FIELDS
from branespace.data_layer.common.agent_custody.graph_sets.events import (
    _ordered_values,
    original_event_store,
)
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.personal_reads import (
    PersonalTurnReadAdapter,
    _parts,
)
from branespace.data_layer.common.agent_custody.turns.records import SELECTION_FIELDS
from branespace.data_layer.common.transactions import operation_fragment
from branespace.data_layer.common.transactions.fact_readers import (
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.phase import owned_storage_phase, repository_write
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.personal_turns import require_local_scope
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def append_transition(
    personal,
    events,
    previous,
    fields,
    timestamp,
    *,
    reason,
    principal_scope,
    allowed_profiles,
    scope,
):
    reader = personal._read_adapter
    phase = owned_storage_phase(personal._transactions, scope)
    if (
        type(previous) is not AgentSessionTurnRecord
        or previous.attachments
        or previous.command_origin != "local.http"
        or type(reader) is not PersonalTurnReadAdapter
        or phase is None
        or scope is None
        or phase.session.personal_turns is not personal
        or events is not phase.session.events
        or not reader._current_readers(personal, phase.observation.history)
    ):
        return NotImplemented
    writer = RelationProjectionWriter(personal._connection, personal._transactions, reader.dialect)
    components = installed_fact_components(reader.dialect)
    if not original_event_store(writer, events) or not fixed_fact_program(components):
        return NotImplemented
    changes = _changes(previous, fields, timestamp, reason)
    if changes is None:
        return NotImplemented
    allowed = {
        (kind, AGENT_SESSION_TURN_EVENT_SOURCE)
        for kind in (
            AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
            AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
        )
    }
    values = _ordered_values(reader.dialect, (fields,), allowed)
    if values is None:
        return NotImplemented
    with personal._snapshot(principal_scope, allowed_profiles, scope) as history:
        current = personal._require_selected(
            personal._read(previous.turn_id, principal_scope, history), allowed_profiles
        )
        if current != previous or previous.accepted_event_sequence <= (
            history.transition_sequence or 0
        ):
            raise AgentSessionTurnValidationError("Personal turn changed before its transition.")
        with (
            repository_write(personal, scope, prompt_unchanged=("catalog", "authorization")),
            operation_fragment(personal._transactions, personal._atomic_projection),
        ):
            _write(writer, values[0], previous, changes)
            return _receipt(
                personal,
                previous,
                fields,
                values[0][0],
                changes,
                principal_scope,
                history,
                components,
            )


def _changes(previous, fields, timestamp, reason):
    payload = fields["payload"]
    if (
        fields["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
        or payload.get("turn_id") != previous.turn_id
        or payload.get("conversation_id") != previous.conversation_id
        or payload.get("previous_revision") != previous.revision
    ):
        return None
    timestamp = validate_timestamp(timestamp)
    if (
        fields["event_type"] == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
        and previous.state is AgentSessionTurnState.QUEUED
    ):
        return dict(
            state=AgentSessionTurnState.RUNNING,
            updated_at=timestamp,
            started_at=timestamp,
            claimed_generation_id=validate_uuid("generation_id", payload["generation_id"]),
            reason_code="dispatch_started",
            reason="Core started durable turn execution.",
        )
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
        return dict(
            state=AgentSessionTurnState.COMPLETED,
            updated_at=timestamp,
            terminal_at=timestamp,
            reason_code="completed",
            reason=reason,
            **{name: payload[name] for name in names},
        )
    return None


def _write(writer, event, previous, changes):
    dialect, connection = writer.dialect, writer.connection
    event_id, kind, actor, source, payload = event
    changes = to_json_compatible(changes)
    if dialect in ("sqlite", "mysql"):
        command = json.dumps(changes, ensure_ascii=True, separators=(",", ":"))
        values = (
            event_id,
            kind,
            actor,
            source,
            payload,
            previous.latest_event_id,
            previous.state.value,
            command,
        )
        if dialect == "sqlite":
            try:
                connection.execute(
                    "INSERT INTO personal_turn_transitions "
                    "(event_id,event_type,actor_id,source,payload,previous_event,previous_state,projection) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    values,
                ).close()
            except sqlite3.IntegrityError as error:
                if str(error) == "personal turn changed":
                    raise AgentSessionTurnValidationError(
                        "Personal turn changed before its transition."
                    ) from error
                raise
            return
        from branespace.data_layer.mysql.database.statements import row

        result = row(
            connection, "CALL core_transition_personal_turn(%s,%s,%s,%s,%s,%s,%s,%s)", values
        )
        affected = result["affected"] if result is not None else None
    else:
        native = _Native(dialect)
        bind, table = native.bind, native.table
        parameters = dict(
            eid=event_id,
            ekind=kind,
            actor=actor,
            source=source,
            payload=payload,
            tid=previous.turn_id,
            rev=previous.revision,
            prev=previous.latest_event_id,
            oldstate=previous.state.value,
        )
        parameters.update(("next_" + k, v) for k, v in changes.items())
        insert = f"INSERT INTO {table('events')} (id,event_type,actor_id,source,payload_json)"
        event_values = (
            " VALUES ("
            + ",".join(bind(k) for k in ("eid", "ekind", "actor", "source", "payload"))
            + ")"
        )
        update = (
            f"UPDATE {table('conversation_agent_turns')} SET revision=revision+1,latest_event_id={bind('eid')},"
            + ",".join(k + "=" + bind("next_" + k) for k in changes)
            + ", latest_event_sequence="
        )
        predicate = (
            f" WHERE turn_id={bind('tid')} AND revision={bind('rev')} AND state={bind('oldstate')}"
            f" AND latest_event_id={bind('prev')}"
        )
        if dialect == "postgresql":
            sql = (
                "WITH new_event AS ("
                + insert
                + event_values
                + " RETURNING sequence) "
                + update
                + "(SELECT sequence FROM new_event)"
                + predicate
                + " RETURNING turn_id"
            )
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
                cursor.execute(
                    sql,
                    dict(_read_parameters(connection, parameters, ("payload",)), affected=count),
                )
                affected = count.getvalue()
        else:
            sql = (
                insert
                + event_values
                + "; "
                + update
                + f"(SELECT sequence FROM {table('events')} WHERE id={bind('eid')})"
                + predicate
                + "; SELECT @@ROWCOUNT AS affected;"
            )
            result = import_module("branespace.data_layer.sqlserver.database.statements").row(
                connection, sql, parameters
            )
            affected = result["affected"] if result else None
    if affected != 1:
        raise AgentSessionTurnValidationError("Personal turn changed before its transition.")


def _turn_receipt_parts(personal, turn_id, conversation_id, components):
    reader = personal._read_adapter
    parts = _parts(
        turn_id,
        None,
        dialect=reader.dialect,
        ownership_columns=reader.ownership._FACT_COLUMNS,
        include_ownership=True,
        new_conversation=conversation_id,
    )
    return (components.identity_parts(), *parts)


def read_turn_event_receipt(
    personal,
    turn_id,
    conversation_id,
    fields,
    event_id,
    principal,
    history,
    components,
    *,
    final=False,
    rows=None,
):
    from branespace.data_layer.common.transactions.admission import writer_receipt_records

    reader = personal._read_adapter
    if rows is None:
        parts = _turn_receipt_parts(personal, turn_id, conversation_id, components)
        rows = (
            writer_receipt_records(personal._transactions._storage_phase, components, parts, 128)
            if final
            else NotImplemented
        )
        if rows is NotImplemented:
            sql, parameters = statement(
                parts, dialect=reader.dialect, maximum_rows=128, independent_owners=True
            )
            rows = components.read(personal._connection, sql, parameters)
    if len(rows) > 128:
        raise TransactionScopeError("Personal turn receipt exceeds its bounded evidence.")
    local = components.identity_decode(
        tuple(row for row in rows if row["record_role"].startswith("identity_"))
    )
    require_local_scope(local, principal)
    result = reader._decode(personal, rows, principal, history, None)
    head = [
        r for r in rows if r["record_role"] == "ctx_lifecycle" and r["ctx_event_id"] == event_id
    ]
    if len(head) != 1 or type(result) is not AgentSessionTurnRecord:
        raise TransactionScopeError("Personal turn receipt lacks its canonical transition.")
    event = event_decoder(reader.dialect)(
        {name: head[0]["ctx_event_" + name] for name in EVENT_FIELDS}
    )
    if (
        event.event_type != fields["event_type"]
        or event.source != fields["source"]
        or event.actor_id != fields["actor_id"]
        or event.payload != fields["payload"]
    ):
        raise TransactionScopeError("Personal turn receipt differs from its canonical event.")
    if reader._share_records(personal):
        from branespace.data_layer.common.transactions.admission_rows import read_observed_record

        phase = personal._transactions._storage_phase
        if (
            read_observed_record(
                phase.session.local_identity,
                participant="local_identity",
                key=(),
                read=lambda: local,
            )
            != local
        ):
            raise TransactionScopeError("Personal turn receipt changed its local identity.")
        if (
            read_observed_record(
                personal,
                participant="personal_turns",
                key=(turn_id, principal, history, None, None, False),
                read=lambda: result,
            )
            != result
        ):
            raise TransactionScopeError("Conflicting personal turn in this writer.")
    return result, event


def _receipt(personal, previous, fields, event_id, changes, principal, history, components):
    result, event = read_turn_event_receipt(
        personal,
        previous.turn_id,
        previous.conversation_id,
        fields,
        event_id,
        principal,
        history,
        components,
        final=True,
    )
    expected = replace(
        previous,
        **changes,
        revision=previous.revision + 1,
        latest_event_id=event_id,
        latest_event_sequence=event.sequence,
    )
    if result != expected or event.sequence <= previous.latest_event_sequence:
        raise TransactionScopeError("Personal turn receipt differs from the requested transition.")
    return result


_COLUMNS = (
    "turn_id",
    "conversation_id",
    "submitted_message_id",
    "submitted_content_object_id",
    *SELECTION_FIELDS,
    "conversation_authority_agent_provider_id",
    "conversation_authority_agent_provider_plugin_id",
    "execution_profile",
    "command_origin",
    "reason_code",
    "reason",
    "created_at",
    "updated_at",
    "web_presenter_session_id",
)


_EVENT_COLUMNS = (
    "accepted_event_id",
    "accepted_event_sequence",
    "latest_event_id",
    "latest_event_sequence",
)


def _supports_acceptance(fields, values, allowed_profiles, scope):
    return not (
        scope is None
        or type(values) is not dict
        or type(fields) is not dict
        or fields.get("event_type") != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or fields.get("source") != AGENT_SESSION_TURN_EVENT_SOURCE
        or values.get("execution_profile")
        not in (
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        )
        or values["execution_profile"] not in allowed_profiles
        or values.get("command_origin") != "local.http"
        or (
            values["execution_profile"] == AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE
            and values.get("web_presenter_session_id") is not None
        )
        or values.get("attachments") != ()
        or values.get("attachment_egress_confirmed") is not False
        or values.get("revision") != 1
        or values.get("state") is not AgentSessionTurnState.QUEUED
        or type(values.get("selection")) is not AgentSessionTurnSelection
    )


def append_queued_acceptance(
    personal, events, fields, values, *, principal_scope, allowed_profiles, scope
):
    if not _supports_acceptance(fields, values, allowed_profiles, scope):
        return NotImplemented
    phase = owned_storage_phase(personal._transactions, scope)
    reader = personal._read_adapter
    if (
        phase is None
        or type(reader) is not PersonalTurnReadAdapter
        or phase.session.personal_turns is not personal
        or phase.session.events is not events
        or not reader._current_readers(personal, phase.observation.history)
    ):
        return NotImplemented
    history = phase.observation.history
    writer = RelationProjectionWriter(personal._connection, personal._transactions, reader.dialect)
    components = installed_fact_components(reader.dialect)
    if not fixed_fact_program(components) or not original_event_store(writer, events):
        return NotImplemented
    accepted = _ordered_values(
        reader.dialect,
        (fields,),
        {(AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE, AGENT_SESSION_TURN_EVENT_SOURCE)},
    )
    if accepted is None:
        return NotImplemented
    selection = values["selection"]
    projected = {
        key: getattr(selection, key) if key in SELECTION_FIELDS else values[key] for key in _COLUMNS
    }
    # Remote adapters also check competing acceptances whose projection is absent.
    if reader.dialect != "sqlite" and personal._turns._active_records(
        values["conversation_id"], history
    ):
        raise AgentSessionTurnValidationError("Conversation has an active turn.")
    with (
        repository_write(personal, scope, prompt_unchanged=("catalog", "authorization")),
        operation_fragment(personal._transactions, personal._atomic_projection),
    ):
        _write_queued_acceptance(writer, accepted[0], projected, history)
        result, event = read_turn_event_receipt(
            personal,
            values["turn_id"],
            values["conversation_id"],
            fields,
            accepted[0][0],
            principal_scope,
            history,
            components,
        )
        expected = AgentSessionTurnRecord(
            **values,
            accepted_event_id=event.id,
            accepted_event_sequence=event.sequence,
            latest_event_id=event.id,
            latest_event_sequence=event.sequence,
        )
        if (
            result != expected
            or event.sequence <= (history.transition_sequence or 0)
            or personal._require_selected(result, allowed_profiles) != result
        ):
            raise TransactionScopeError("Accepted turn differs from its canonical receipt.")
    return result


@dataclass(frozen=True, slots=True)
class _GraphTurn:
    fields: dict
    columns: dict
    history_id: str
    previous: AgentSessionTurnRecord | None
    receipt_parts: tuple
    handoff: object = None
    reservation: object = None
    construction: dict | None = None

    def write_document(self, writer, graph, event, input_args=()):
        change = json.dumps(self.columns, ensure_ascii=True, separators=(",", ":"))
        old = self.previous
        args = (
            *graph,
            *event,
            change,
            old.latest_event_id if old else None,
            old.state.value if old else None,
        )
        if writer.dialect == "sqlite":
            name = "queued_turn_messages" if input_args else "personal_turn_message_publications"
            if input_args and old is not None:
                name = "queued_turn_answers"
            args += input_args
            if self.reservation is not None:
                name = "reserved_queued_turn_messages"
                args += (json.dumps(self.reservation.expected_values(), ensure_ascii=True),)
            try:
                writer.connection.execute(
                    f"INSERT INTO {name} VALUES (" + ",".join("?" for _ in args) + ")", args
                ).close()
            except sqlite3.IntegrityError as error:
                if str(error) == "personal turn changed":
                    raise AgentSessionTurnValidationError(
                        "Personal turn changed before publication."
                    ) from error
                raise
        else:
            from branespace.data_layer.mysql.database.statements import execute, row

            name = "core_publish_queued_turn_message" if input_args else "core_publish_turn_message"
            if input_args and old is not None:
                name = "core_publish_queued_turn_answer"
            args = (*args, self.history_id, *input_args)
            if self.reservation is not None:
                name = "core_publish_reserved_queued_turn"
                expected = self.reservation.expected_values()
                expected["storage_key"] = expected["storage_key"].hex()
                args += (json.dumps(expected, ensure_ascii=True),)
            sql = f"CALL {name}(" + ",".join("%s" for _ in args) + ")"
            if old is None and not input_args:
                execute(writer.connection, sql, args)
            else:
                affected = row(writer.connection, sql, args)
                if affected is None or affected["affected"] != 1:
                    raise AgentSessionTurnValidationError(
                        "Personal turn changed before publication."
                    )

    def projection_sql(self, dialect, eid):
        native = _Native(dialect)
        bind = native.bind
        events = "written_events" if dialect == "postgresql" else native.table("events")
        turns = native.table("conversation_agent_turns")
        params = {"mt_event": eid, **{"mt_" + key: value for key, value in self.columns.items()}}
        event = bind("mt_event")
        body = " AND EXISTS (SELECT 1 FROM written_body_ref)" if dialect == "postgresql" else ""
        if self.previous is None:
            params["mt_history"] = self.history_id
            names = (*_COLUMNS, "history_id", "state", "revision", *_EVENT_COLUMNS)
            cells = (
                *(bind("mt_" + key) for key in _COLUMNS),
                bind("mt_history"),
                "'queued'",
                "1",
                "e.id",
                "e.sequence",
                "e.id",
                "e.sequence",
            )
            return (
                f"INSERT INTO {turns} ("
                + ",".join(names)
                + ") SELECT "
                + ",".join(cells)
                + f" FROM {events} e WHERE e.id={event}"
                + body,
                params,
            )
        previous = self.previous
        params.update(
            mt_expected=previous.revision,
            mt_id=previous.turn_id,
            mt_current=previous.latest_event_id,
            mt_oldstate=previous.state.value,
        )
        return (
            f"UPDATE {turns} SET revision=revision+1,latest_event_id={event},latest_event_sequence="
            + f"(SELECT sequence FROM {events} WHERE id={event}),"
            + ",".join(k + "=" + bind("mt_" + k) for k in self.columns)
            + f" WHERE turn_id={bind('mt_id')} AND state={bind('mt_oldstate')} AND revision={bind('mt_expected')}"
            + f" AND latest_event_id={bind('mt_current')}"
            + body,
            params,
        )


def publish_turn_message(
    personal,
    registry,
    content_store,
    events,
    message,
    fields,
    *,
    principal_scope,
    allowed_profiles,
    scope,
    previous=None,
    values=None,
    timestamp=None,
    reason=None,
    queued_claim=None,
    queued_answer_input=None,
    discover_queued_answer=False,
    queued_reservation=None,
    construction_provenance=None,
):
    """The personal writer owns graph, body, lifecycle event, projection and their readback."""
    from branespace.kernel.domain.substrate.objects import ObjectId
    from branespace.kernel.ports.agents.personal_turns import PersonalTurnMessage

    phase = owned_storage_phase(personal._transactions, scope)
    reader = personal._read_adapter
    if (
        phase is None
        or scope is None
        or type(reader) is not PersonalTurnReadAdapter
        or type(message) is not PersonalTurnMessage
        or type(fields) is not dict
        or phase.session.personal_turns is not personal
        or phase.session.events is not events
        or phase.session.brane_commands is not registry
        or not registry.supports_linked_content(scope, content_store)
        or not reader._current_readers(personal, phase.observation.history)
        or len(message.content) > 65536
        or len(message.preceding_relations) + len(message.relations) > 26
    ):
        return NotImplemented
    components = installed_fact_components(reader.dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    history = phase.observation.history
    payload = fields["payload"]
    if previous is None:
        if not _supports_acceptance(fields, values, allowed_profiles, scope):
            return NotImplemented
        columns = {
            k: getattr(values["selection"], k) if k in SELECTION_FIELDS else values[k]
            for k in _COLUMNS
        }
        tid, cid = values["turn_id"], values["conversation_id"]
        message_key, object_key = (
            values["submitted_message_id"],
            values["submitted_content_object_id"],
        )
        if reader.dialect != "sqlite" and personal._turns._active_records(cid, history):
            raise AgentSessionTurnValidationError("Conversation has an active turn.")
    else:
        if (
            type(previous) is not AgentSessionTurnRecord
            or previous.attachments
            or values is not None
            or fields.get("event_type") != AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE
            or previous.command_origin != "local.http"
        ):
            return NotImplemented
        changes = _changes(previous, fields, timestamp, reason)
        if changes is None:
            return NotImplemented
        columns = to_json_compatible(changes)
        tid, cid = previous.turn_id, previous.conversation_id
        message_key, object_key = payload["output_message_id"], payload["output_content_object_id"]
        with personal._snapshot(principal_scope, allowed_profiles, scope) as current_history:
            current = personal._require_selected(
                personal._read(tid, principal_scope, current_history), allowed_profiles
            )
            if (
                current_history != history
                or current != previous
                or previous.accepted_event_sequence <= (history.transition_sequence or 0)
            ):
                raise AgentSessionTurnValidationError("Personal turn changed before publication.")
    if (
        message.message_id != message_key
        or message.parent[0] != cid
        or payload["turn_id"] != tid
        or payload["conversation_id"] != cid
        or ObjectId.from_bytes(message.content).value != object_key
    ):
        raise AgentSessionTurnValidationError("Personal turn message differs from its transition.")
    handoff = None
    if queued_claim is not None:
        from branespace.data_layer.common.agent_custody.inputs.turn_publication import InputHandoff

        if previous is not None or values["command_origin"] != "local.http":
            return NotImplemented
        handoff = InputHandoff.prepare(queued_claim, personal, principal_scope, scope, cid, tid)
        if handoff is NotImplemented:
            return NotImplemented
    elif previous is not None and (queued_answer_input is not None or discover_queued_answer):
        from branespace.data_layer.common.agent_custody.inputs.turn_publication import InputHandoff

        handoff = InputHandoff.for_answer(
            queued_answer_input, personal, phase, principal_scope, previous
        )
    reservation = None
    if queued_reservation is not None:
        from branespace.data_layer.common.transactions.canonical_commands.receipt_rows import (
            QueuedReceipt,
        )

        if previous is not None or handoff is None or not handoff.creates_link:
            return NotImplemented
        reservation = QueuedReceipt.prepare(phase.session, reader.dialect, queued_reservation)
        if reservation is None:
            return NotImplemented
    construction = None
    if construction_provenance is not None:
        from branespace.kernel.domain.tools.agent.authority.response_construction import (
            CONSTRUCTION_EVENT,
        )

        if previous is None:
            return NotImplemented
        construction = dict(
            event_type=CONSTRUCTION_EVENT,
            actor_id=fields["actor_id"],
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload={**construction_provenance, "output_message_id": message.message_id},
        )
    command = _GraphTurn(
        fields,
        columns,
        history.history_id,
        previous,
        _turn_receipt_parts(personal, tid, cid, components),
        handoff,
        reservation,
        construction,
    )
    with operation_fragment(personal._transactions, personal._atomic_projection):
        written = registry._publish_linked_graph(
            scope=scope,
            actor_id=fields["actor_id"],
            parent=message.parent,
            nodes=message.nodes,
            relations=message.relations,
            preceding_relations=message.preceding_relations,
            preceding_actor_id=message.preceding_actor_id,
            required_branes=message.required_branes,
            structured_content=(content_store, message.message_id, message.schema, message.content),
            turn=command,
        )
        if written is NotImplemented:
            return NotImplemented
        event, turn_rows = written
        result, head = read_turn_event_receipt(
            personal,
            tid,
            cid,
            fields,
            event.id,
            principal_scope,
            history,
            components,
            rows=turn_rows,
        )
        if previous is None:
            expected = AgentSessionTurnRecord(
                **values,
                accepted_event_id=event.id,
                accepted_event_sequence=event.sequence,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
            )
        else:
            expected = replace(
                previous,
                **changes,
                revision=previous.revision + 1,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
            )
        if (
            result != expected
            or head != event
            or event.sequence
            <= (previous.latest_event_sequence if previous else history.transition_sequence or 0)
            or personal._require_selected(result, allowed_profiles) != result
        ):
            raise TransactionScopeError("Personal turn message differs from its canonical receipt.")
        if reservation is not None:
            return result, handoff.linked, reservation.confirm(result, event)
    return result if handoff is None else (result, handoff.linked)


def _write_queued_acceptance(writer, event, columns, history):
    native, connection = _Native(writer.dialect), writer.connection
    eid, kind, actor, source, envelope = event
    if native.dialect in ("sqlite", "mysql"):
        args = (
            eid,
            kind,
            actor,
            source,
            envelope,
            json.dumps(columns, ensure_ascii=True, separators=(",", ":")),
        )
        if native.dialect == "sqlite":
            connection.execute(
                "INSERT INTO personal_turn_acceptances VALUES (?,?,?,?,?,?)", args
            ).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(
                connection,
                "CALL core_accept_presented_turn(%s,%s,%s,%s,%s,%s,%s)",
                (*args, history.history_id),
            )
        return
    bind = native.bind
    parameters = dict(
        columns,
        accept_eid=eid,
        accept_kind=kind,
        accept_actor=actor,
        accept_source=source,
        accept_payload=envelope,
        accept_history=history.history_id,
    )
    event_sql = (
        f"INSERT INTO {native.table('events')} (id,event_type,actor_id,source,payload_json) VALUES ("
        + ",".join(
            bind(name)
            for name in (
                "accept_eid",
                "accept_kind",
                "accept_actor",
                "accept_source",
                "accept_payload",
            )
        )
        + ")"
    )
    names = (*_COLUMNS, "history_id", "state", "revision", *_EVENT_COLUMNS)
    values = (
        *map(bind, _COLUMNS),
        bind("accept_history"),
        "'queued'",
        "1",
        "e.id",
        "e.sequence",
        "e.id",
        "e.sequence",
    )
    prefix = (
        f"INSERT INTO {native.table('conversation_agent_turns')} ("
        + ",".join(names)
        + ") SELECT "
        + ",".join(values)
        + " FROM "
    )
    if native.dialect == "postgresql":
        with connection.execute(
            f"WITH accepted AS ({event_sql} RETURNING id,sequence) " + prefix + "accepted e",
            parameters,
        ):
            return
    projected = prefix + native.table("events") + " e WHERE e.id=" + bind("accept_eid")
    if native.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import _read_parameters

        with connection.cursor() as cursor:
            cursor.execute(
                "BEGIN " + event_sql + "; " + projected + "; END;",
                _read_parameters(connection, parameters, ("accept_payload",)),
            )
    else:
        statements = import_module("branespace.data_layer.sqlserver.database.statements")
        statements.execute(connection, event_sql + "; " + projected, parameters)
