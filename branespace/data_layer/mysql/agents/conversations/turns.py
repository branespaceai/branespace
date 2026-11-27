"""Native persistence for direct managed and bounded personal history turns."""

import json
from contextlib import contextmanager, nullcontext
from dataclasses import replace

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.mysql.agents.conversations.attachments import (
    insert_attachments,
    read_attachments,
    require_attachment_facts,
)
from branespace.data_layer.mysql.database.statements import (
    execute as _execute,
)
from branespace.data_layer.mysql.database.statements import (
    row as _row,
)
from branespace.data_layer.mysql.database.statements import (
    rows as _rows,
)
from branespace.data_layer.mysql.runtime.history import (
    MySQLHistoryReader,
)
from branespace.data_layer.mysql.substrate.events import _event
from branespace.kernel.domain.agents.sessions.personal_turns import require_turn_facts
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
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

_FUNCTION_TOOL_PROFILES = (
    FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

_STANDARD_AGENT_PROFILES = (
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
)

_SELECTION = (
    "preset_id",
    "preset_revision",
    "preset_display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
)
_FIELDS = tuple(
    name
    for name in AgentSessionTurnRecord.__dataclass_fields__
    if name
    not in {
        "selection",
        "attachments",
        "attachment_egress_confirmed",
    }
)
_MUTABLE = (
    "state",
    "revision",
    "claimed_generation_id",
    "agent_run_invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "output_message_id",
    "output_content_object_id",
    "latest_event_id",
    "latest_event_sequence",
    "reason_code",
    "reason",
    "updated_at",
    "started_at",
    "terminal_at",
)
_TURN_EVENTS = (
    "kernel.conversation.turn.accepted",
    "kernel.conversation.turn.dispatch_started",
    "kernel.conversation.turn.agent_run_bound",
    "kernel.conversation.turn.cancellation_requested",
    "kernel.conversation.turn.cancelled",
    "kernel.conversation.turn.completed",
    "kernel.conversation.turn.failed",
    "kernel.conversation.turn.outcome_unknown",
)
_ACTIVE_EVENTS = _TURN_EVENTS[:4]
_ACCEPTED_HISTORY = (
    "CASE WHEN (JSON_CONTAINS_PATH(payload_json,'one','$.managed')=1) THEN (CASE WHEN "
    "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.managed.history_id')) "
    "COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.managed.history_id')) COLLATE "
    "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.managed.history_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') "
    "THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.managed.history_id')) COLLATE "
    "utf8mb4_0900_bin) END END) ELSE %(initial_history)s END"
)
_TURN_KEY = (
    "CASE WHEN ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    "'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.turn_id')) COLLATE utf8mb4_0900_bin)) END)='string') THEN (CASE WHEN "
    "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) "
    "END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) END "
    "END) END"
)
_TURN_MATCH = (
    "((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE utf8mb4_0900_bin) "
    "WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' "
    "ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.turn_id')) COLLATE "
    "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
    "'$.turn_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(turn_id)s)"
)
_CONVERSATION_MATCH = (
    "((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.conversation_id')) COLLATE "
    "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    "'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.conversation_id')) COLLATE utf8mb4_0900_bin)) END)='string' AND "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.conversation_id')) COLLATE "
    "utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(conversation_id)s)"
)
_EVENT_BINDS = {f"kind_{index}": kind for index, kind in enumerate(_TURN_EVENTS)}
_EVENT_NAMES = ",".join("%(" + name + ")s" for name in _EVENT_BINDS)
_ACTIVE_NAMES = ",".join(f"%(kind_{index})s" for index in range(len(_ACTIVE_EVENTS)))


class MySQLAgentSessionTurnStore:
    def __init__(
        self, connection, transactions, conversations, *, history=None, expected_history=None
    ):
        self._connection = connection
        self._transactions = transactions
        self._conversations = conversations
        self._history = (
            history if history is not None else MySQLHistoryReader(connection, transactions)
        )
        self._expected_history = expected_history

    @contextmanager
    def _snapshot(self):
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            yield

    def _current_history(self):
        for participant in (self._history, self._conversations):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError("Turn participants belong to another storage session.")
        return self._history.require_current(self._expected_history)

    def insert_queued(self, record, *, attachment_relation_ids=()):
        self._transactions.require_writable(self._connection)
        if (
            record.state is not AgentSessionTurnState.QUEUED
            or record.revision != 1
            or record.execution_profile
            not in {
                AGENT_SESSION_EXECUTION_PROFILE,
                AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
                AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
                AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
                *_FUNCTION_TOOL_PROFILES,
                *_STANDARD_AGENT_PROFILES,
            }
            or (
                record.web_presenter_session_id is not None
                and record.execution_profile
                not in (*_FUNCTION_TOOL_PROFILES, *_STANDARD_AGENT_PROFILES)
            )
            or (
                record.execution_profile
                == AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
                and record.command_origin not in {"local.cli", "local.http"}
            )
            or (
                record.execution_profile in _STANDARD_AGENT_PROFILES
                and record.command_origin not in {"local.cli", "local.http"}
            )
            or (
                record.execution_profile in _FUNCTION_TOOL_PROFILES
                and record.command_origin not in {"local.cli", "local.http", "remote.channel"}
            )
            or (
                record.command_origin == "remote.channel"
                and (
                    record.execution_profile not in _FUNCTION_TOOL_PROFILES
                    or record.web_presenter_session_id is not None
                    or record.attachments
                    or attachment_relation_ids
                )
            )
            or (
                record.command_origin == "managed.http"
                and (
                    record.execution_profile
                    not in (
                        AGENT_SESSION_EXECUTION_PROFILE,
                        AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
                    )
                )
            )
        ):
            raise AgentSessionTurnValidationError(
                "Only an initial admitted direct, personal or remote Agent turn is supported."
            )
        require_turn_facts(record, self._facts(record.turn_id))
        history = self._current_history()
        accepted = self._accepted(record.turn_id)
        history_id = self._accepted_history(record, accepted, history)
        if history_id != history.history_id:
            raise AgentSessionTurnValidationError(
                "Prior-history turns cannot acquire new execution."
            )
        if (
            record.latest_event_id != accepted["id"]
            or record.latest_event_sequence != accepted["sequence"]
        ):
            raise AgentSessionTurnValidationError("Initial turn differs from its accepted event.")
        self._active_records(record.conversation_id, history, exclude_turn_id=record.turn_id)
        require_attachment_facts(
            self._connection, self._transactions, record, attachment_relation_ids
        )
        values = {name: getattr(record, name) for name in _FIELDS}
        values |= {name: getattr(record.selection, name) for name in _SELECTION}
        values["history_id"] = history_id
        with self._transactions.savepoint():
            _execute(
                self._connection,
                "INSERT INTO conversation_agent_turns ("
                + ",".join(values)
                + ") VALUES ("
                + ",".join("%(" + name + ")s" for name in values)
                + ")",
                values,
            )
            insert_attachments(self._connection, record, attachment_relation_ids)
            return self._required(record.turn_id)

    def mark_running(
        self, *, turn_id, expected_revision, generation_id, event_id, event_sequence, timestamp
    ):
        return self._change(
            turn_id,
            expected_revision,
            AgentSessionTurnState.QUEUED,
            state=AgentSessionTurnState.RUNNING,
            claimed_generation_id=generation_id,
            latest_event_id=event_id,
            latest_event_sequence=event_sequence,
            reason_code="dispatch_started",
            reason="Core started durable turn execution.",
            updated_at=timestamp,
            started_at=timestamp,
        )

    def mark_cancellation_requested(
        self, *, turn_id, expected_revision, event_id, event_sequence, timestamp
    ):
        return self._change(
            turn_id,
            expected_revision,
            AgentSessionTurnState.RUNNING,
            state=AgentSessionTurnState.CANCELLATION_REQUESTED,
            latest_event_id=event_id,
            latest_event_sequence=event_sequence,
            reason_code="cancellation_requested",
            reason="Core accepted cancellation and fenced output publication.",
            updated_at=timestamp,
        )

    def mark_cancelled(
        self,
        *,
        scope=None,
        turn_id,
        expected_revision,
        expected_state,
        event_id,
        event_sequence,
        timestamp,
        agent_run_invocation_id=None,
        job_id=None,
        run_id=None,
        move_id=None,
    ):
        if expected_state not in {
            AgentSessionTurnState.QUEUED,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }:
            raise AgentSessionTurnValidationError("cancellation source state is invalid.")
        return self._change(
            turn_id,
            expected_revision,
            expected_state,
            scope=scope,
            state=AgentSessionTurnState.CANCELLED,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            latest_event_id=event_id,
            latest_event_sequence=event_sequence,
            reason_code="operator_cancelled",
            reason="Core cancelled the durable turn.",
            updated_at=timestamp,
            terminal_at=timestamp,
        )

    def mark_terminal(
        self,
        *,
        scope=None,
        turn_id,
        expected_revision,
        state,
        expected_state=AgentSessionTurnState.RUNNING,
        event_id,
        event_sequence,
        reason_code,
        reason,
        timestamp,
        agent_run_invocation_id,
        job_id,
        run_id,
        move_id,
        output_message_id=None,
        output_content_object_id=None,
    ):
        if state not in {
            AgentSessionTurnState.COMPLETED,
            AgentSessionTurnState.FAILED,
            AgentSessionTurnState.OUTCOME_UNKNOWN,
        }:
            raise AgentSessionTurnValidationError("terminal turn state is invalid.")
        if expected_state not in {
            AgentSessionTurnState.RUNNING,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }:
            raise AgentSessionTurnValidationError("terminal source state is invalid.")
        return self._change(
            turn_id,
            expected_revision,
            expected_state,
            scope=scope,
            state=state,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            output_message_id=output_message_id,
            output_content_object_id=output_content_object_id,
            latest_event_id=event_id,
            latest_event_sequence=event_sequence,
            reason_code=reason_code,
            reason=reason,
            updated_at=timestamp,
            terminal_at=timestamp,
        )

    def _change(self, turn_id, revision, expected_state, *, scope=None, **changes):
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._transactions.require_writable(self._connection)
        previous = self._required(turn_id)
        require_turn_facts(
            previous, self._facts(turn_id, through_sequence=previous.latest_event_sequence)
        )
        history = self._current_history()
        accepted = self._accepted(previous.turn_id)
        projected = _row(
            self._connection,
            "SELECT history_id FROM conversation_agent_turns WHERE turn_id=%(turn_id)s",
            {"turn_id": previous.turn_id},
        )
        history_id = self._accepted_history(previous, accepted, history)
        if history_id != history.history_id or projected["history_id"] != history_id:
            raise AgentSessionTurnValidationError(
                "Prior-history turns cannot change execution state."
            )
        if (
            type(revision) is not int
            or revision < 1
            or previous.revision != revision
            or previous.state != expected_state
        ):
            raise AgentSessionTurnValidationError("turn revision or state is no longer current.")
        current = replace(previous, revision=revision + 1, **changes)
        if current.latest_event_sequence <= previous.latest_event_sequence:
            raise AgentSessionTurnValidationError(
                "turn transition event is not newer than current state."
            )
        require_turn_facts(current, self._facts(turn_id))
        values = {name: getattr(current, name) for name in _MUTABLE}
        values |= {
            "turn_id": previous.turn_id,
            "expected_revision": revision,
            "expected_state": previous.state.value,
            "expected_event": previous.latest_event_id,
        }
        values = to_json_compatible(values)
        with (
            repository_write(self, scope) if scope is not None else nullcontext(),
            self._transactions.savepoint(),
        ):
            changed = _execute(
                self._connection,
                (
                    f"UPDATE conversation_agent_turns SET "
                    f"{','.join(name + '=%(' + name + ')s' for name in _MUTABLE)}"
                    f" WHERE turn_id=%(turn_id)s AND revision=%(expected_revision)s AND "
                    f"state=%(expected_state)s AND latest_event_id=%(expected_event)s"
                ),
                values,
            )
            if changed != 1:
                raise AgentSessionTurnValidationError("turn transition is no longer current.")
            return self._required(turn_id)

    def get(self, turn_id):
        turn_id = validate_uuid("turn_id", turn_id)
        with self._snapshot():
            history = self._current_history()
            accepted = self._accepted(turn_id, allow_missing=True)
            if accepted is None:
                projected = _row(
                    self._connection,
                    "SELECT turn_id FROM conversation_agent_turns WHERE turn_id=%(turn_id)s",
                    {"turn_id": turn_id},
                )
                if projected is not None:
                    raise AgentSessionTurnValidationError(
                        "Turn has no unique canonical acceptance."
                    )
                return None
            conversation_id = json.loads(accepted["payload_json"]).get("conversation_id")
            record, _ = self._canonical_latest(
                accepted, conversation_id, history, unique_turn=turn_id
            )
            return record

    def _projection(self, turn_id):
        from branespace.data_layer.common.agent_custody.turns.records import read_projection

        return read_projection(
            self._connection,
            validate_uuid("turn_id", turn_id),
            dialect="mysql",
            decode_with_attachments=self._record,
            original=(
                getattr(self._record, "__func__", None) is _PROJECTION_RECORD
                and require_attachment_facts is _ATTACHMENT_VALIDATOR
                and read_attachments is _ATTACHMENT_READER
            ),
        )

    def active_for_conversation(self, conversation_id):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with self._snapshot():
            history = self._current_history()
            current = [
                record
                for record, cohort in self._active_records(conversation_id, history)
                if cohort == history.history_id
            ]
            if len(current) > 1:
                raise AgentSessionTurnValidationError(
                    "Current history has conflicting active turns."
                )
            return current[0] if current else None

    def _active_records(self, conversation_id, history, *, exclude_turn_id=None):
        from branespace.data_layer.common.agent_custody.turns.candidates import active_candidate_ids

        identities = active_candidate_ids(
            self, conversation_id, history, self._active_candidate_ids
        )
        records = []
        for identity in identities:
            # insert_queued owns this exact newly appended acceptance, which
            # legitimately has no projection until the same writer inserts it.
            if exclude_turn_id is not None and identity == exclude_turn_id:
                continue
            record, cohort = self._canonical_latest(
                self._accepted(identity), conversation_id, history
            )
            if record.state not in {
                AgentSessionTurnState.QUEUED,
                AgentSessionTurnState.RUNNING,
                AgentSessionTurnState.CANCELLATION_REQUESTED,
            }:
                raise AgentSessionTurnValidationError(
                    "Canonical active turn differs from projection."
                )
            records.append((record, cohort))
        return records

    def _active_candidate_ids(self, conversation_id):
        rows = _rows(
            self._connection,
            (
                f"WITH accepted AS (SELECT "
                f"{_TURN_KEY}"
                f" AS turn_id FROM events WHERE event_type='kernel.conversation.turn.accepted' "
                f"AND "
                f"{_CONVERSATION_MATCH}"
                f"), heads AS (SELECT event_type,"
                f"{_TURN_KEY}"
                f" AS turn_id, ROW_NUMBER() OVER (PARTITION BY "
                f"{_TURN_KEY}"
                f" ORDER BY sequence DESC) AS position FROM events WHERE event_type IN ("
                f"{_EVENT_NAMES}"
                f")), canonical AS (SELECT a.turn_id FROM accepted a LEFT JOIN heads h ON "
                f"h.turn_id=a.turn_id WHERE a.turn_id IS NULL OR (h.position=1 AND h.event_type "
                f"IN ("
                f"{_ACTIVE_NAMES}"
                f"))) SELECT turn_id FROM canonical UNION SELECT turn_id FROM "
                f"conversation_agent_turns WHERE conversation_id=%(conversation_id)s AND state "
                f"IN ('queued','running','cancellation_requested')"
            ),
            _EVENT_BINDS | {"conversation_id": conversation_id},
        )
        return tuple(row["turn_id"] for row in rows)

    def latest_for_conversation(self, conversation_id):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with self._snapshot():
            history = self._current_history()
            self._active_records(conversation_id, history)
            accepted = _row(
                self._connection,
                (
                    f"SELECT * FROM events WHERE event_type='kernel.conversation.turn.accepted' "
                    f"AND "
                    f"{_CONVERSATION_MATCH}"
                    f" AND (("
                    f"{_ACCEPTED_HISTORY}"
                    f")=%(current_history)s OR sequence>%(cutover)s) ORDER BY sequence DESC "
                    f"LIMIT 1"
                ),
                {
                    "conversation_id": conversation_id,
                    "initial_history": history.identity.history_id,
                    "current_history": history.history_id,
                    "cutover": history.transition_sequence or 0,
                },
            )
            projected = _row(
                self._connection,
                (
                    "SELECT turn_id FROM conversation_agent_turns WHERE "
                    "conversation_id=%(conversation_id)s AND history_id=%(current_history)s "
                    "ORDER BY accepted_event_sequence DESC LIMIT 1"
                ),
                {"conversation_id": conversation_id, "current_history": history.history_id},
            )
            if accepted is None:
                if projected is not None:
                    raise AgentSessionTurnValidationError("Canonical latest turn is unavailable.")
                return None
            record, cohort = self._canonical_latest(accepted, conversation_id, history)
            if (
                cohort != history.history_id
                or projected is None
                or projected["turn_id"] != record.turn_id
            ):
                raise AgentSessionTurnValidationError("Canonical latest turn is unavailable.")
            return record

    def _canonical_latest(self, accepted, conversation_id, history, *, unique_turn=None):
        try:
            payload = json.loads(accepted["payload_json"])
            turn_id = validate_uuid("turn_id", payload["turn_id"])
            if turn_id != unique_turn and self._accepted(turn_id)["id"] != accepted["id"]:
                raise ValueError
            projected = _row(
                self._connection,
                (
                    "SELECT * FROM conversation_agent_turns WHERE turn_id=%(turn_id)s AND "
                    "conversation_id=%(conversation_id)s"
                ),
                {"turn_id": turn_id, "conversation_id": conversation_id},
            )
            if projected is None:
                raise ValueError
            record = self._record(projected)
            facts = self._facts(turn_id)
            require_turn_facts(record, facts)
            history_id = self._accepted_history(
                record, accepted, history, last_sequence=facts[-1].sequence
            )
            if projected["history_id"] != history_id:
                raise ValueError
            return record, history_id
        except KeyError, TypeError, ValueError:
            raise AgentSessionTurnValidationError(
                "Canonical latest turn projection is unavailable."
            ) from None

    def _facts(self, turn_id, *, through_sequence=None):
        # Nine is one beyond the existing domain owner's bounded lifecycle proof.
        values = _rows(
            self._connection,
            (
                f"SELECT * FROM events WHERE "
                f"{_TURN_MATCH}"
                f" AND event_type IN ("
                f"{_EVENT_NAMES}"
                f") AND (%(through_sequence)s IS NULL OR sequence<=%(through_sequence)s) ORDER "
                f"BY sequence LIMIT 9"
            ),
            _EVENT_BINDS | {"turn_id": turn_id, "through_sequence": through_sequence},
        )
        return tuple(_event(value) for value in values)

    def _accepted(self, turn_id, *, allow_missing=False):
        values = _rows(
            self._connection,
            (
                f"SELECT * FROM events WHERE event_type='kernel.conversation.turn.accepted' AND "
                f"{_TURN_MATCH}"
                f" ORDER BY sequence LIMIT 2"
            ),
            {"turn_id": validate_uuid("turn_id", turn_id)},
        )
        if allow_missing and not values:
            return None
        if len(values) != 1:
            raise AgentSessionTurnValidationError("Turn has no unique canonical acceptance.")
        return values[0]

    def _accepted_history(self, record, accepted, history, *, last_sequence=None):
        try:
            payload = json.loads(accepted["payload_json"])
            if (
                accepted["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
                or accepted["event_type"] != "kernel.conversation.turn.accepted"
                or accepted["id"] != record.accepted_event_id
                or accepted["sequence"] != record.accepted_event_sequence
            ):
                raise ValueError
            for field in (
                "turn_id",
                "conversation_id",
                "submitted_message_id",
                "submitted_content_object_id",
                "execution_profile",
                "command_origin",
            ):
                if payload[field] != getattr(record, field):
                    raise ValueError
            if "managed" in payload:
                managed = payload["managed"]
                if (
                    record.command_origin != "managed.http"
                    or managed["store_id"] != history.identity.store_id
                    or accepted["actor_id"] != managed["principal_id"]
                ):
                    raise ValueError
                history_id = validate_uuid("history_id", managed["history_id"])
            else:
                if record.command_origin == "managed.http":
                    raise ValueError
                history_id = history.identity.history_id
            self._history.require_fact_history(
                history_id, accepted["sequence"], last_sequence=last_sequence
            )
            return history_id
        except KeyError, TypeError, ValueError:
            raise AgentSessionTurnValidationError(
                "Turn acceptance history is unavailable."
            ) from None

    def list_for_conversation(self, *, conversation_id, limit, after_sequence=None):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(limit) is not int or not 1 <= limit <= 101:
            raise AgentSessionTurnValidationError("turn limit must be between 1 and 101.")
        if after_sequence is not None and (type(after_sequence) is not int or after_sequence < 0):
            raise AgentSessionTurnValidationError("turn cursor is invalid.")
        with self._snapshot():
            values = _rows(
                self._connection,
                (
                    "SELECT * FROM conversation_agent_turns WHERE "
                    "conversation_id=%(conversation_id)s AND "
                    "accepted_event_sequence>%(after_sequence)s ORDER BY "
                    "accepted_event_sequence LIMIT %(limit)s"
                ),
                {
                    "conversation_id": conversation_id,
                    "after_sequence": 0 if after_sequence is None else after_sequence,
                    "limit": limit,
                },
            )
            return tuple(self.get(value["turn_id"]) for value in values)

    def get_session(self, conversation_id):
        with self._snapshot():
            self._current_history()
            return self._conversations.get_session(conversation_id)

    def history_before(self, *, conversation_id, before_sequence, limit):
        from branespace.kernel.domain.agents.sessions.history_contracts import (
            CONVERSATION_HISTORY_PAGE_SIZE,
        )

        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(limit) is not int or not 1 <= limit <= CONVERSATION_HISTORY_PAGE_SIZE:
            raise AgentSessionTurnValidationError("history candidate limit is invalid.")
        if before_sequence is not None and (
            type(before_sequence) is not int or before_sequence < 1
        ):
            raise AgentSessionTurnValidationError("history cursor is invalid.")
        with self._snapshot():
            values = _rows(
                self._connection,
                (
                    f"WITH facts AS (SELECT id,sequence,event_type,"
                    f"{_TURN_KEY}"
                    f" AS turn_id FROM events WHERE "
                    f"{_CONVERSATION_MATCH}"
                    f" AND event_type IN ("
                    f"{_EVENT_NAMES}"
                    f")), heads AS (SELECT f.*,ROW_NUMBER() OVER (PARTITION BY turn_id ORDER BY "
                    f"sequence DESC) AS position FROM facts f) SELECT t.*,a.id AS "
                    f"canonical_accepted_id,a.sequence AS canonical_accepted_sequence, h.id AS "
                    f"canonical_latest_id,h.sequence AS canonical_latest_sequence FROM facts a "
                    f"JOIN heads h ON h.turn_id=a.turn_id AND h.position=1 LEFT JOIN "
                    f"conversation_agent_turns t ON t.turn_id=a.turn_id AND "
                    f"t.conversation_id=%(conversation_id)s WHERE "
                    f"a.event_type='kernel.conversation.turn.accepted' AND h.event_type IN "
                    f"('kernel.conversation.turn.completed','kernel.conversation.turn.failed','k"
                    f"ernel.conversation.turn.cancelled') AND (%(before_sequence)s IS NULL OR "
                    f"a.sequence<%(before_sequence)s) ORDER BY a.sequence DESC LIMIT %(limit)s"
                ),
                _EVENT_BINDS
                | {
                    "conversation_id": conversation_id,
                    "before_sequence": before_sequence,
                    "limit": limit,
                },
            )
            for value in values:
                if (
                    value["turn_id"] is None
                    or value["accepted_event_id"] != value["canonical_accepted_id"]
                    or value["accepted_event_sequence"] != value["canonical_accepted_sequence"]
                    or value["latest_event_id"] != value["canonical_latest_id"]
                    or value["latest_event_sequence"] != value["canonical_latest_sequence"]
                ):
                    raise AgentSessionTurnValidationError(
                        "Canonical history projection is unavailable."
                    )
            return tuple(self.get(value["turn_id"]) for value in values)

    def _required(self, turn_id):
        record = self._projection(turn_id)
        if record is None:
            raise AgentSessionTurnValidationError("session turn was not persisted.")
        return record

    def _record(self, row):
        attachments, relation_ids = read_attachments(self._connection, row["turn_id"])
        record = AgentSessionTurnRecord(
            **{name: row[name] for name in _FIELDS},
            selection=AgentSessionTurnSelection(**{name: row[name] for name in _SELECTION}),
            attachments=attachments,
            attachment_egress_confirmed=bool(attachments),
        )
        require_attachment_facts(self._connection, self._transactions, record, relation_ids)
        return record


_PROJECTION_RECORD = MySQLAgentSessionTurnStore._record
_ATTACHMENT_VALIDATOR = require_attachment_facts
_ATTACHMENT_READER = read_attachments
