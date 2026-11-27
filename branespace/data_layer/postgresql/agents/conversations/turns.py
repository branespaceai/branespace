"""Native persistence for direct managed and bounded personal history turns."""

import json
from contextlib import nullcontext
from dataclasses import replace

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.agents.conversations.attachments import (
    insert_attachments,
    read_attachments,
    require_attachment_facts,
)
from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryReader,
    history_snapshot,
)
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
    "CASE WHEN payload_json::jsonb ? 'managed' "
    "THEN payload_json::jsonb->'managed'->>'history_id' ELSE %s END"
)


class PostgreSQLAgentSessionTurnStore:
    def __init__(
        self, connection, transactions, conversations, *, history=None, expected_history=None
    ):
        self._connection = connection
        self._transactions = transactions
        self._conversations = conversations
        self._history = (
            history if history is not None else PostgreSQLHistoryReader(connection, transactions)
        )
        self._expected_history = expected_history

    def _current_history(self):
        if (
            self._history._connection is not self._connection
            or self._history._transactions is not self._transactions
        ):
            raise TransactionScopeError("Turn history belongs to another storage session.")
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
        columns = (*_FIELDS, *_SELECTION, "history_id")
        with self._transactions.savepoint():
            self._connection.execute(
                "INSERT INTO conversation_agent_turns ("
                + ", ".join(columns)
                + ") VALUES ("
                + ", ".join("%s" for _ in columns)
                + ")",
                (
                    *[getattr(record, name) for name in _FIELDS],
                    *[getattr(record.selection, name) for name in _SELECTION],
                    history_id,
                ),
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
        history = self._current_history()
        accepted = self._accepted(previous.turn_id)
        row = self._connection.execute(
            "SELECT history_id FROM conversation_agent_turns WHERE turn_id = %s",
            (previous.turn_id,),
        ).fetchone()
        history_id = self._accepted_history(previous, accepted, history)
        if history_id != history.history_id or row["history_id"] != history_id:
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
        parameters = to_json_compatible(
            [
                *[getattr(current, name) for name in _MUTABLE],
                previous.turn_id,
                revision,
                previous.state.value,
                previous.latest_event_id,
            ]
        )
        with repository_write(self, scope) if scope is not None else nullcontext():
            cursor = self._connection.execute(
                "UPDATE conversation_agent_turns SET "
                + ", ".join(name + " = %s" for name in _MUTABLE)
                + " WHERE turn_id = %s AND revision = %s AND state = %s AND latest_event_id = %s",
                parameters,
            )
            if cursor.rowcount != 1:
                raise AgentSessionTurnValidationError("turn transition is no longer current.")
            return self._required(turn_id)

    def get(self, turn_id):
        turn_id = validate_uuid("turn_id", turn_id)
        with history_snapshot(self._connection):
            history = self._current_history()
            accepted = self._accepted(turn_id, allow_missing=True)
            if accepted is None:
                row = self._connection.execute(
                    "SELECT turn_id FROM conversation_agent_turns WHERE turn_id = %s", (turn_id,)
                ).fetchone()
                if row is not None:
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
            dialect="postgresql",
            decode_with_attachments=self._record,
            original=(
                getattr(self._record, "__func__", None) is _PROJECTION_RECORD
                and require_attachment_facts is _ATTACHMENT_VALIDATOR
                and read_attachments is _ATTACHMENT_READER
            ),
        )

    def active_for_conversation(self, conversation_id):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with history_snapshot(self._connection):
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
            if identity == exclude_turn_id:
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
        # Validate every retained active candidate before excluding its history.
        # Missing old projections cannot silently erase retained work evidence.
        rows = self._connection.execute(
            "WITH accepted AS (SELECT *, payload_json::jsonb->>'turn_id' COLLATE \"C\" AS turn_id "
            "FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
            "AND payload_json::jsonb->>'conversation_id' COLLATE \"C\" = %s), "
            "canonical AS (SELECT a.turn_id FROM accepted a JOIN LATERAL "
            "(SELECT event_type FROM events e WHERE e.payload_json::jsonb->>'turn_id' "
            'COLLATE "C" = a.turn_id AND e.event_type = ANY(%s) '
            "ORDER BY sequence DESC LIMIT 1) latest ON TRUE WHERE latest.event_type = ANY(%s)) "
            "SELECT turn_id FROM canonical UNION SELECT turn_id FROM conversation_agent_turns "
            "WHERE conversation_id = %s "
            "AND state IN ('queued','running','cancellation_requested')",
            (
                conversation_id,
                list(_TURN_EVENTS),
                list(_ACTIVE_EVENTS),
                conversation_id,
            ),
        ).fetchall()
        return tuple(row["turn_id"] for row in rows)

    def latest_for_conversation(self, conversation_id):
        conversation_id = validate_uuid("conversation_id", conversation_id)
        with history_snapshot(self._connection):
            history = self._current_history()
            self._active_records(conversation_id, history)
            accepted = self._connection.execute(
                "SELECT * FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
                "AND payload_json::jsonb->>'conversation_id' COLLATE \"C\" = %s "
                "AND ((" + _ACCEPTED_HISTORY + ') COLLATE "C" = %s OR sequence > %s) '
                "ORDER BY sequence DESC LIMIT 1",
                (
                    conversation_id,
                    history.identity.history_id,
                    history.history_id,
                    history.transition_sequence or 0,
                ),
            ).fetchone()
            projected = self._connection.execute(
                "SELECT turn_id FROM conversation_agent_turns "
                "WHERE conversation_id = %s AND history_id = %s "
                "ORDER BY accepted_event_sequence DESC LIMIT 1",
                (conversation_id, history.history_id),
            ).fetchone()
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
            row = self._connection.execute(
                "SELECT * FROM conversation_agent_turns WHERE turn_id = %s AND conversation_id = %s",
                (turn_id, conversation_id),
            ).fetchone()
            latest = self._connection.execute(
                "SELECT * FROM events WHERE payload_json::jsonb->>'turn_id' COLLATE \"C\" = %s "
                "AND event_type IN ('kernel.conversation.turn.accepted',"
                "'kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent"
                "_run_bound','kernel.conversation.turn.cancellation_requested',"
                "'kernel.conversation.turn.cancelled','kernel.conversation.turn.completed',"
                "'kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') "
                "ORDER BY sequence DESC LIMIT 1",
                (turn_id,),
            ).fetchone()
            if row is None or latest is None:
                raise ValueError
            record = self._record(row)
            history_id = self._accepted_history(
                record, accepted, history, last_sequence=latest["sequence"]
            )
            if row["history_id"] != history_id:
                raise ValueError
            current = json.loads(latest["payload_json"])
            suffix = {"queued": "accepted", "running": "dispatch_started"}.get(
                record.state, record.state.value
            )
            if (
                record.state is AgentSessionTurnState.RUNNING
                and record.agent_run_invocation_id is not None
            ):
                if (
                    record.execution_profile not in _FUNCTION_TOOL_PROFILES
                    or any(
                        current.get(key) != getattr(record, key)
                        for key in (
                            "agent_run_invocation_id",
                            "job_id",
                            "run_id",
                            "execution_profile",
                        )
                    )
                    or current.get("generation_id") != record.claimed_generation_id
                ):
                    raise ValueError
                suffix = "agent_run_bound"
            if (
                accepted["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
                or record.accepted_event_id != accepted["id"]
                or record.accepted_event_sequence != accepted["sequence"]
                or record.latest_event_id != latest["id"]
                or record.latest_event_sequence != latest["sequence"]
                or latest["source"] != AGENT_SESSION_TURN_EVENT_SOURCE
                or latest["event_type"] != "kernel.conversation.turn." + suffix
                or current["turn_id"] != turn_id
                or current["conversation_id"] != conversation_id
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
            if record.command_origin == "managed.http":
                provider = payload["agent_provider_plugin_id"]
                latest_actor = (
                    provider
                    if record.state in {"completed", "failed", "outcome_unknown"}
                    else payload["managed"]["principal_id"]
                )
                if (
                    provider != record.selection.agent_provider_plugin_id
                    or accepted["actor_id"] != payload["managed"]["principal_id"]
                    or latest["actor_id"] != latest_actor
                ):
                    raise ValueError
            if record.state is AgentSessionTurnState.QUEUED:
                if latest["id"] != accepted["id"] or record.revision != 1:
                    raise ValueError
            elif (
                latest["sequence"] <= accepted["sequence"]
                or type(current["previous_revision"]) is not int
                or current["previous_revision"] != record.revision - 1
            ):
                raise ValueError
            return record, history_id
        except KeyError, TypeError, ValueError:
            raise AgentSessionTurnValidationError(
                "Canonical latest turn projection is unavailable."
            ) from None

    def _accepted(self, turn_id, *, allow_missing=False):
        rows = self._connection.execute(
            "SELECT * FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
            "AND payload_json::jsonb->>'turn_id' COLLATE \"C\" = %s ORDER BY sequence LIMIT 2",
            (turn_id,),
        ).fetchall()
        if allow_missing and not rows:
            return None
        if len(rows) != 1:
            raise AgentSessionTurnValidationError("Turn has no unique canonical acceptance.")
        return rows[0]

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
        rows = self._connection.execute(
            "SELECT * FROM conversation_agent_turns WHERE conversation_id = %s "
            "AND accepted_event_sequence > %s ORDER BY accepted_event_sequence LIMIT %s",
            (conversation_id, 0 if after_sequence is None else after_sequence, limit),
        ).fetchall()
        return tuple(self._record(row) for row in rows)

    def get_session(self, conversation_id):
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
        rows = self._connection.execute(
            "WITH facts AS (SELECT id, sequence, event_type, payload_json::jsonb->>'turn_id' COLLATE \"C\" AS turn_id "
            "FROM events WHERE payload_json::jsonb->>'conversation_id' COLLATE \"C\" = %s AND event_type IN "
            "('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started',"
            "'kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled',"
            "'kernel.conversation.turn.completed','kernel.conversation.turn.failed',"
            "'kernel.conversation.turn.outcome_unknown')), "
            "latest AS (SELECT DISTINCT ON (turn_id) * FROM facts ORDER BY turn_id, sequence DESC) "
            "SELECT t.*, a.id AS canonical_accepted_id, a.sequence AS canonical_accepted_sequence, "
            "latest.id AS canonical_latest_id, latest.sequence AS canonical_latest_sequence "
            "FROM facts a JOIN latest ON latest.turn_id = a.turn_id "
            "LEFT JOIN conversation_agent_turns t ON t.turn_id = a.turn_id AND t.conversation_id = %s "
            "WHERE a.event_type = 'kernel.conversation.turn.accepted' AND latest.event_type IN "
            "('kernel.conversation.turn.completed','kernel.conversation.turn.failed',"
            "'kernel.conversation.turn.cancelled') "
            + ("" if before_sequence is None else "AND a.sequence < %s ")
            + "ORDER BY a.sequence DESC LIMIT %s",
            (conversation_id, conversation_id, limit)
            if before_sequence is None
            else (conversation_id, conversation_id, before_sequence, limit),
        ).fetchall()
        for row in rows:
            if (
                row["turn_id"] is None
                or row["accepted_event_id"] != row["canonical_accepted_id"]
                or row["accepted_event_sequence"] != row["canonical_accepted_sequence"]
                or row["latest_event_id"] != row["canonical_latest_id"]
                or row["latest_event_sequence"] != row["canonical_latest_sequence"]
            ):
                raise AgentSessionTurnValidationError(
                    "Canonical history projection is unavailable."
                )
        return tuple(self._record(row) for row in rows)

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


_PROJECTION_RECORD = PostgreSQLAgentSessionTurnStore._record
_ATTACHMENT_VALIDATOR = require_attachment_facts
_ATTACHMENT_READER = read_attachments
