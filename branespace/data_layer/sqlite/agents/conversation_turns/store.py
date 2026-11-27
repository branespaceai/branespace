from __future__ import annotations

import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    validate_function_tool_turn_run_bound,
)

from .cohorts import CURRENT_TRANSITION, TRANSITION_BEFORE


class AgentSessionTurnReadError(RuntimeError):
    """Raised when the rebuildable conversation-turn projection is unreadable."""


@dataclass(frozen=True, slots=True)
class CompletedConversationTurnCandidate:
    turn_id: str
    accepted_event_sequence: int
    submitted_message_id: str
    submitted_content_object_id: str
    output_message_id: str
    output_content_object_id: str


class SQLiteAgentSessionTurnStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection, self._transactions = connection, transactions

    def insert_queued(
        self,
        record: AgentSessionTurnRecord,
        *,
        attachment_relation_ids: tuple[str, ...] = (),
    ) -> AgentSessionTurnRecord:
        if record.state is not AgentSessionTurnState.QUEUED:
            raise AgentSessionTurnValidationError("only a queued turn can be inserted.")
        selection = record.selection
        self._connection.execute(
            f"""
            INSERT INTO conversation_agent_turns (
                history_transition_id, turn_id,
                conversation_id,
                submitted_message_id,
                submitted_content_object_id,
                preset_id,
                preset_revision,
                preset_display_name,
                agent_provider_id,
                agent_provider_plugin_id,
                conversation_authority_agent_provider_id,
                conversation_authority_agent_provider_plugin_id,
                web_presenter_session_id,
                model_provider_id,
                model_provider_plugin_id,
                model_id,
                execution_profile,
                state,
                revision,
                command_origin,
                claimed_generation_id,
                agent_run_invocation_id,
                job_id,
                run_id,
                move_id,
                output_message_id,
                output_content_object_id,
                accepted_event_id,
                accepted_event_sequence,
                latest_event_id,
                latest_event_sequence,
                reason_code,
                reason,
                created_at,
                updated_at,
                started_at,
                terminal_at
            )
            VALUES (
                {TRANSITION_BEFORE}, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                'queued', 1, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
                ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL
            )
            """,
            (
                record.accepted_event_sequence,
                record.turn_id,
                record.conversation_id,
                record.submitted_message_id,
                record.submitted_content_object_id,
                selection.preset_id,
                selection.preset_revision,
                selection.preset_display_name,
                selection.agent_provider_id,
                selection.agent_provider_plugin_id,
                record.conversation_authority_agent_provider_id,
                record.conversation_authority_agent_provider_plugin_id,
                record.web_presenter_session_id,
                selection.model_provider_id,
                selection.model_provider_plugin_id,
                selection.model_id,
                record.execution_profile,
                record.command_origin,
                record.accepted_event_id,
                record.accepted_event_sequence,
                record.latest_event_id,
                record.latest_event_sequence,
                record.reason_code,
                record.reason,
                record.created_at,
                record.updated_at,
            ),
        )
        if len(attachment_relation_ids) != len(record.attachments):
            raise AgentSessionTurnValidationError(
                "attachment relation identities do not match the turn."
            )
        if record.attachments:
            from branespace.data_layer.common.agent_custody.turns.records import (
                insert_turn_attachments,
            )

            insert_turn_attachments(
                self._connection, record, attachment_relation_ids, dialect="sqlite"
            )
        return self._required(record.turn_id)

    def insert_session_metadata(
        self,
        *,
        conversation_id: str,
        source_event_id: str,
        source_event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        source_event_id = validate_uuid("source_event_id", source_event_id)
        timestamp = validate_timestamp(timestamp)
        if type(source_event_sequence) is not int or source_event_sequence < 1:
            raise AgentSessionTurnValidationError("source event sequence is invalid.")
        self._connection.execute(
            """
            INSERT INTO conversation_agent_sessions (
                conversation_id,
                title_override,
                archived,
                revision,
                latest_event_id,
                latest_event_sequence,
                created_at,
                updated_at
            ) VALUES (?, NULL, 0, 1, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                source_event_id,
                source_event_sequence,
                timestamp,
                timestamp,
            ),
        )
        return self._required_session(conversation_id)

    def update_session_metadata(
        self,
        *,
        conversation_id: str,
        expected_revision: int,
        title_override: str | None,
        archived: bool,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionRecord:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("session revision is invalid.")
        if title_override is not None:
            title_override = validate_session_title(title_override)
        if type(archived) is not bool:
            raise AgentSessionTurnValidationError("session archived flag is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("session event sequence is invalid.")
        cursor = self._connection.execute(
            """
            UPDATE conversation_agent_sessions
            SET title_override = ?,
                archived = ?,
                revision = revision + 1,
                latest_event_id = ?,
                latest_event_sequence = ?,
                updated_at = ?
            WHERE conversation_id = ? AND revision = ?
            """,
            (
                title_override,
                int(archived),
                event_id,
                event_sequence,
                timestamp,
                conversation_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise AgentSessionTurnValidationError("session metadata revision is no longer current.")
        return self._required_session(conversation_id)

    def mark_running(
        self,
        *,
        turn_id: str,
        expected_revision: int,
        generation_id: str,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord:
        turn_id = validate_uuid("turn_id", turn_id)
        generation_id = validate_uuid("generation_id", generation_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("expected revision is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("event sequence is invalid.")
        cursor = self._connection.execute(
            """
            UPDATE conversation_agent_turns
            SET state = 'running',
                revision = revision + 1,
                claimed_generation_id = ?,
                latest_event_id = ?,
                latest_event_sequence = ?,
                reason_code = 'dispatch_started',
                reason = 'Core started durable turn execution.',
                updated_at = ?,
                started_at = ?
            WHERE turn_id = ? AND state = 'queued' AND revision = ?
            """,
            (
                generation_id,
                event_id,
                event_sequence,
                timestamp,
                timestamp,
                turn_id,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise AgentSessionTurnValidationError("queued turn claim is no longer current.")
        return self._required(turn_id)

    def mark_function_tool_run_bound(
        self, *, expected, payload, event_id, event_sequence, timestamp
    ) -> AgentSessionTurnRecord:
        value = validate_function_tool_turn_run_bound(payload)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if (
            value["turn_id"] != expected.turn_id
            or value["previous_revision"] != expected.revision
            or value["generation_id"] != expected.claimed_generation_id
            or type(event_sequence) is not int
            or event_sequence <= expected.latest_event_sequence
        ):
            raise AgentSessionTurnValidationError("function-tool turn binding is invalid.")
        cursor = self._connection.execute(
            """UPDATE conversation_agent_turns SET
                revision = revision + 1, agent_run_invocation_id = ?, job_id = ?, run_id = ?,
                latest_event_id = ?, latest_event_sequence = ?, updated_at = ?,
                reason_code = 'agent_run_bound', reason = 'Core bound the approved Agent Run.'
            WHERE turn_id = ? AND state = 'running' AND revision = ?
                AND latest_event_id = ? AND claimed_generation_id = ?
                AND execution_profile = ? AND agent_run_invocation_id IS NULL
                AND job_id IS NULL AND run_id IS NULL AND move_id IS NULL""",
            (
                value["agent_run_invocation_id"],
                value["job_id"],
                value["run_id"],
                event_id,
                event_sequence,
                timestamp,
                expected.turn_id,
                expected.revision,
                expected.latest_event_id,
                value["generation_id"],
                value["execution_profile"],
            ),
        )
        if cursor.rowcount != 1:
            raise AgentSessionTurnValidationError("function-tool turn binding is not current.")
        return self._required(expected.turn_id)

    def mark_cancellation_requested(
        self,
        *,
        turn_id: str,
        expected_revision: int,
        event_id: str,
        event_sequence: int,
        timestamp: str,
    ) -> AgentSessionTurnRecord:
        turn_id = validate_uuid("turn_id", turn_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("expected revision is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("event sequence is invalid.")
        cursor = self._connection.execute(
            """
            UPDATE conversation_agent_turns
            SET state = 'cancellation_requested',
                revision = revision + 1,
                latest_event_id = ?,
                latest_event_sequence = ?,
                reason_code = 'cancellation_requested',
                reason = 'Core accepted cancellation and fenced output publication.',
                updated_at = ?
            WHERE turn_id = ? AND state = 'running' AND revision = ?
            """,
            (event_id, event_sequence, timestamp, turn_id, expected_revision),
        )
        if cursor.rowcount != 1:
            raise AgentSessionTurnValidationError("running turn cancellation is no longer current.")
        return self._required(turn_id)

    def mark_cancelled(
        self,
        *,
        scope=None,
        turn_id: str,
        expected_revision: int,
        expected_state: AgentSessionTurnState,
        event_id: str,
        event_sequence: int,
        timestamp: str,
        agent_run_invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        move_id: str | None = None,
    ) -> AgentSessionTurnRecord:
        if expected_state not in {
            AgentSessionTurnState.QUEUED,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }:
            raise AgentSessionTurnValidationError("cancellation source state is invalid.")
        turn_id = validate_uuid("turn_id", turn_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("expected revision is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("event sequence is invalid.")
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        parameters = to_json_compatible(
            [
                agent_run_invocation_id,
                job_id,
                run_id,
                move_id,
                event_id,
                event_sequence,
                timestamp,
                timestamp,
                turn_id,
                expected_state.value,
                expected_revision,
            ]
        )
        with repository_write(self, scope) if scope is not None else nullcontext():
            cursor = self._connection.execute(
                """
                UPDATE conversation_agent_turns
                SET state = 'cancelled',
                    revision = revision + 1,
                    agent_run_invocation_id = ?,
                    job_id = ?,
                    run_id = ?,
                    move_id = ?,
                    latest_event_id = ?,
                    latest_event_sequence = ?,
                    reason_code = 'operator_cancelled',
                    reason = 'Core cancelled the durable turn.',
                    updated_at = ?,
                    terminal_at = ?
                WHERE turn_id = ? AND state = ? AND revision = ?
                """,
                parameters,
            )
            if cursor.rowcount != 1:
                raise AgentSessionTurnValidationError("turn cancellation is no longer current.")
            return self._required(turn_id)

    def mark_terminal(
        self,
        *,
        scope=None,
        turn_id: str,
        expected_revision: int,
        state: AgentSessionTurnState,
        expected_state: AgentSessionTurnState = AgentSessionTurnState.RUNNING,
        event_id: str,
        event_sequence: int,
        reason_code: str,
        reason: str,
        timestamp: str,
        agent_run_invocation_id: str | None,
        job_id: str | None,
        run_id: str | None,
        move_id: str | None,
        output_message_id: str | None = None,
        output_content_object_id: str | None = None,
    ) -> AgentSessionTurnRecord:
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
        turn_id = validate_uuid("turn_id", turn_id)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if type(expected_revision) is not int or expected_revision < 1:
            raise AgentSessionTurnValidationError("expected revision is invalid.")
        if type(event_sequence) is not int or event_sequence < 1:
            raise AgentSessionTurnValidationError("event sequence is invalid.")
        if scope is not None:
            self._transactions.require_active_for_connection(scope, connection=self._connection)
        parameters = to_json_compatible(
            [
                state.value,
                agent_run_invocation_id,
                job_id,
                run_id,
                move_id,
                output_message_id,
                output_content_object_id,
                event_id,
                event_sequence,
                reason_code,
                reason,
                timestamp,
                timestamp,
                turn_id,
                expected_state.value,
                expected_revision,
            ]
        )
        with repository_write(self, scope) if scope is not None else nullcontext():
            cursor = self._connection.execute(
                """
                UPDATE conversation_agent_turns
                SET state = ?,
                    revision = revision + 1,
                    agent_run_invocation_id = ?,
                    job_id = ?,
                    run_id = ?,
                    move_id = ?,
                    output_message_id = ?,
                    output_content_object_id = ?,
                    latest_event_id = ?,
                    latest_event_sequence = ?,
                    reason_code = ?,
                    reason = ?,
                    updated_at = ?,
                    terminal_at = ?
                WHERE turn_id = ? AND state = ? AND revision = ?
                """,
                parameters,
            )
            if cursor.rowcount != 1:
                raise AgentSessionTurnValidationError("active turn terminalization is not current.")
            return self._required(turn_id)

    def get(self, turn_id: str) -> AgentSessionTurnRecord | None:
        from branespace.data_layer.common.agent_custody.turns.records import read_projection

        return read_projection(
            self._connection,
            validate_uuid("turn_id", turn_id),
            dialect="sqlite",
            decode_with_attachments=self._record_from_row,
            decode_empty=_record_from_row,
            original=getattr(self._record_from_row, "__func__", None) is _PROJECTION_RECORD,
        )

    def latest_for_conversation(self, conversation_id: str) -> AgentSessionTurnRecord | None:
        from .history import latest_turn_record

        return latest_turn_record(
            self._connection,
            conversation_id=conversation_id,
            record_from_row=self._record_from_row,
        )

    def active_for_conversation(self, conversation_id: str) -> AgentSessionTurnRecord | None:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        # The queue owner may already have proved there are no active projection
        # rows anywhere, in the same excluded writer. SQLite's ordinary query
        # below selects only from this projection.
        from branespace.data_layer.common.transactions.admission_rows import (
            phase_record_observations,
        )
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        transactions = self._transactions
        phase = getattr(transactions, "_storage_phase", None)
        if (
            type(phase) is StorageObservationPhase
            and phase.session.turns is self
            and phase.session._connection is self._connection
            and phase.session.transactions is transactions
        ):
            phase.require_scope(phase.scope)
            retained = phase_record_observations(phase)
            if retained is not None:
                rows = retained.retained(("personal_turns", ("worker_frontier",)))
                if type(rows) is tuple and len(rows) == 1 and rows[0]["has_active"] == 0:
                    return None
        row = self._connection.execute(
            _TURN_SELECT
            + " WHERE conversation_id = ? "
            + f"AND history_transition_id IS {CURRENT_TRANSITION} "
            + "AND state IN ('queued', 'running', 'cancellation_requested') "
            + "ORDER BY accepted_event_sequence LIMIT 1",
            (conversation_id,),
        ).fetchone()
        return None if row is None else self._record_from_row(row)

    def next_queued(self) -> AgentSessionTurnRecord | None:
        row = self._connection.execute(
            _TURN_SELECT + f" WHERE history_transition_id IS {CURRENT_TRANSITION} "
            "AND state = 'queued' ORDER BY accepted_event_sequence LIMIT 1"
        ).fetchone()
        return None if row is None else self._record_from_row(row)

    def list_running(self, *, limit: int) -> tuple[AgentSessionTurnRecord, ...]:
        _validate_limit(limit)
        rows = self._connection.execute(
            _TURN_SELECT
            + f" WHERE history_transition_id IS {CURRENT_TRANSITION} "
            + "AND state IN ('running', 'cancellation_requested') "
            + "ORDER BY accepted_event_sequence LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(self._record_from_row(row) for row in rows)

    def has_nonterminal_for_preset_revision(
        self,
        *,
        preset_id: str,
        preset_revision: str,
    ) -> bool:
        """Return whether one durable nonterminal turn retains an exact preset revision."""

        exact_preset_id = validate_preset_id(preset_id)
        exact_preset_revision = validate_preset_revision(preset_revision)
        row = self._connection.execute(
            f"""
            SELECT 1
            FROM conversation_agent_turns
            WHERE preset_id = ?
              AND preset_revision = ?
              AND history_transition_id IS {CURRENT_TRANSITION}
              AND state IN ('queued', 'running', 'cancellation_requested')
            LIMIT 1
            """,
            (exact_preset_id, exact_preset_revision),
        ).fetchone()
        return row is not None

    def list_for_conversation(
        self,
        *,
        conversation_id: str,
        limit: int,
        after_sequence: int | None = None,
    ) -> tuple[AgentSessionTurnRecord, ...]:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        _validate_limit(limit)
        if after_sequence is not None and (type(after_sequence) is not int or after_sequence < 0):
            raise AgentSessionTurnValidationError("turn cursor is invalid.")
        if after_sequence is None:
            rows = self._connection.execute(
                _TURN_SELECT
                + " WHERE conversation_id = ? ORDER BY accepted_event_sequence LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        else:
            rows = self._connection.execute(
                _TURN_SELECT
                + " WHERE conversation_id = ? AND accepted_event_sequence > ? "
                + "ORDER BY accepted_event_sequence LIMIT ?",
                (conversation_id, after_sequence, limit),
            ).fetchall()
        return tuple(self._record_from_row(row) for row in rows)

    def history_before(self, *, conversation_id, before_sequence, limit):
        from .history import terminal_history_records

        return terminal_history_records(
            self._connection,
            conversation_id=conversation_id,
            before_sequence=before_sequence,
            limit=limit,
            record_from_row=self._record_from_row,
        )

    def completed_before(
        self,
        *,
        conversation_id: str,
        accepted_event_sequence: int,
        limit: int,
    ) -> tuple[CompletedConversationTurnCandidate, ...]:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        if type(accepted_event_sequence) is not int or accepted_event_sequence < 1:
            raise AgentSessionTurnValidationError("turn watermark is invalid.")
        _validate_limit(limit)
        rows = self._connection.execute(
            """
            SELECT
                turn_id,
                accepted_event_sequence,
                submitted_message_id,
                submitted_content_object_id,
                output_message_id,
                output_content_object_id
            FROM conversation_agent_turns
            WHERE conversation_id = ?
              AND state = 'completed'
              AND accepted_event_sequence < ?
            ORDER BY accepted_event_sequence DESC
            LIMIT ?
            """,
            (conversation_id, accepted_event_sequence, limit),
        ).fetchall()
        return tuple(
            CompletedConversationTurnCandidate(
                turn_id=row["turn_id"],
                accepted_event_sequence=row["accepted_event_sequence"],
                submitted_message_id=row["submitted_message_id"],
                submitted_content_object_id=row["submitted_content_object_id"],
                output_message_id=row["output_message_id"],
                output_content_object_id=row["output_content_object_id"],
            )
            for row in rows
        )

    def get_session(self, conversation_id: str) -> AgentSessionRecord | None:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        row = self._connection.execute(
            _SESSION_SELECT + " AND b.id = ?",
            (conversation_id,),
        ).fetchone()
        return None if row is None else _session_from_row(row)

    def list_sessions(
        self,
        *,
        limit: int,
        include_archived: bool = False,
    ) -> tuple[AgentSessionRecord, ...]:
        _validate_limit(limit)
        if type(include_archived) is not bool:
            raise AgentSessionTurnValidationError("include_archived is invalid.")
        rows = self._connection.execute(
            _SESSION_SELECT
            + ("" if include_archived else " AND s.archived = 0")
            + " ORDER BY updated_at DESC, conversation_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(_session_from_row(row) for row in rows)

    def _required(self, turn_id: str) -> AgentSessionTurnRecord:
        record = self.get(turn_id)
        if record is None:
            raise AgentSessionTurnValidationError("session turn was not persisted.")
        return record

    def _record_from_row(self, row: sqlite3.Row) -> AgentSessionTurnRecord:
        attachment_rows = self._connection.execute(
            """
            SELECT
                position,
                artifact_id,
                artifact_version_id,
                content_object_id,
                display_name,
                media_type,
                size_bytes,
                egress_confirmed
            FROM conversation_agent_turn_attachments
            WHERE turn_id = ?
            ORDER BY position
            """,
            (row["turn_id"],),
        ).fetchall()
        attachments = tuple(
            AgentSessionTurnAttachment(
                position=item["position"],
                artifact_id=item["artifact_id"],
                artifact_version_id=item["artifact_version_id"],
                content_object_id=item["content_object_id"],
                display_name=item["display_name"],
                media_type=item["media_type"],
                size_bytes=item["size_bytes"],
            )
            for item in attachment_rows
        )
        return _record_from_row(
            row,
            attachments=attachments,
            attachment_egress_confirmed=bool(attachment_rows),
        )

    def _required_session(self, conversation_id: str) -> AgentSessionRecord:
        record = self.get_session(conversation_id)
        if record is None:
            raise AgentSessionTurnValidationError("agent session metadata was not persisted.")
        return record


def read_agent_session_turn(path: Path, *, turn_id: str) -> AgentSessionTurnRecord | None:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentSessionTurnStore(connection).get(turn_id)
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError, AgentSessionTurnValidationError) as exc:
        raise AgentSessionTurnReadError("session turn could not be read.") from exc


def read_agent_session_turns(
    path: Path,
    *,
    conversation_id: str,
    limit: int,
    after_sequence: int | None = None,
) -> tuple[AgentSessionTurnRecord, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentSessionTurnStore(connection).list_for_conversation(
                conversation_id=conversation_id,
                limit=limit,
                after_sequence=after_sequence,
            )
        finally:
            connection.close()
    except (OSError, sqlite3.Error, OverflowError, AgentSessionTurnValidationError) as exc:
        raise AgentSessionTurnReadError("session turns could not be read.") from exc


def has_nonterminal_agent_turn_for_sequential_preset_revision(
    *,
    path: Path,
    preset_id: str,
    preset_revision: str,
) -> bool:
    """Read the exact nonterminal-turn fence used by bounded profile migration."""

    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteAgentSessionTurnStore(connection).has_nonterminal_for_preset_revision(
                preset_id=preset_id,
                preset_revision=preset_revision,
            )
        finally:
            connection.close()
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        ValueError,
        AgentSessionTurnValidationError,
    ) as exc:
        raise AgentSessionTurnReadError("session turn fence could not be read.") from exc


_TURN_SELECT = """
SELECT
    turn_id,
    conversation_id,
    submitted_message_id,
    submitted_content_object_id,
    preset_id,
    preset_revision,
    preset_display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    conversation_authority_agent_provider_id,
    conversation_authority_agent_provider_plugin_id,
    web_presenter_session_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    execution_profile,
    state,
    revision,
    command_origin,
    claimed_generation_id,
    agent_run_invocation_id,
    job_id,
    run_id,
    move_id,
    output_message_id,
    output_content_object_id,
    accepted_event_id,
    accepted_event_sequence,
    latest_event_id,
    latest_event_sequence,
    reason_code,
    reason,
    created_at,
    updated_at,
    started_at,
    terminal_at
FROM conversation_agent_turns
"""

_SESSION_COLUMNS = f"""
SELECT
    b.id AS conversation_id,
    b.source_event_id AS source_event_id,
    b.created_at AS created_at,
    MAX(s.updated_at, COALESCE(
        (SELECT t.updated_at
         FROM conversation_agent_turns AS t
         WHERE t.conversation_id = b.id
         ORDER BY t.accepted_event_sequence DESC
         LIMIT 1),
        b.created_at
    )) AS updated_at,
    (SELECT COUNT(*)
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id) AS turn_count,
    (SELECT t.submitted_content_object_id
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS first_submitted_content_object_id,
    (SELECT t.turn_id
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence DESC
     LIMIT 1) AS latest_turn_id,
    (SELECT t.state
     FROM conversation_agent_turns AS t
     WHERE t.conversation_id = b.id
     ORDER BY t.accepted_event_sequence DESC
     LIMIT 1) AS latest_turn_state,
    (SELECT t.turn_id
     FROM conversation_agent_turns AS t INDEXED BY conversation_agent_turns_conversation_sequence_idx
     WHERE t.conversation_id = b.id
       AND t.history_transition_id IS {CURRENT_TRANSITION}
       AND t.state IN ('queued', 'running', 'cancellation_requested')
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS active_turn_id,
    (SELECT t.state
     FROM conversation_agent_turns AS t INDEXED BY conversation_agent_turns_conversation_sequence_idx
     WHERE t.conversation_id = b.id
       AND t.history_transition_id IS {CURRENT_TRANSITION}
       AND t.state IN ('queued', 'running', 'cancellation_requested')
     ORDER BY t.accepted_event_sequence
     LIMIT 1) AS active_turn_state,
    s.title_override AS title_override,
    s.archived AS archived,
    s.revision AS session_revision,
    s.latest_event_id AS metadata_event_id,
    s.latest_event_sequence AS metadata_event_sequence"""
_SESSION_FROM = """
FROM branes AS b
JOIN conversation_agent_sessions AS s ON s.conversation_id = b.id"""
_SESSION_WHERE = """
WHERE b.brane_type = 'core.conversation'
"""

_SESSION_SELECT = _SESSION_COLUMNS + _SESSION_FROM + _SESSION_WHERE
_PRIVATE_SESSION_SELECT = (
    _SESSION_COLUMNS
    + ", own.ownership_relation_id AS owner_relation_id, own.source_event_id AS owner_event_id"
    + _SESSION_FROM
    + "\nJOIN resource_ownerships own ON own.resource_id = b.id"
    + _SESSION_WHERE
)


def _record_from_row(
    row: sqlite3.Row,
    *,
    attachments: tuple[AgentSessionTurnAttachment, ...] = (),
    attachment_egress_confirmed: bool = False,
) -> AgentSessionTurnRecord:
    return AgentSessionTurnRecord(
        turn_id=row["turn_id"],
        conversation_id=row["conversation_id"],
        submitted_message_id=row["submitted_message_id"],
        submitted_content_object_id=row["submitted_content_object_id"],
        selection=AgentSessionTurnSelection(
            preset_id=row["preset_id"],
            preset_revision=row["preset_revision"],
            preset_display_name=row["preset_display_name"],
            agent_provider_id=row["agent_provider_id"],
            agent_provider_plugin_id=row["agent_provider_plugin_id"],
            model_provider_id=row["model_provider_id"],
            model_provider_plugin_id=row["model_provider_plugin_id"],
            model_id=row["model_id"],
        ),
        state=row["state"],
        revision=row["revision"],
        command_origin=row["command_origin"],
        claimed_generation_id=row["claimed_generation_id"],
        agent_run_invocation_id=row["agent_run_invocation_id"],
        job_id=row["job_id"],
        run_id=row["run_id"],
        move_id=row["move_id"],
        output_message_id=row["output_message_id"],
        output_content_object_id=row["output_content_object_id"],
        accepted_event_id=row["accepted_event_id"],
        accepted_event_sequence=row["accepted_event_sequence"],
        latest_event_id=row["latest_event_id"],
        latest_event_sequence=row["latest_event_sequence"],
        reason_code=row["reason_code"],
        reason=row["reason"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        terminal_at=row["terminal_at"],
        attachments=attachments,
        attachment_egress_confirmed=attachment_egress_confirmed,
        execution_profile=row["execution_profile"],
        conversation_authority_agent_provider_id=row["conversation_authority_agent_provider_id"],
        conversation_authority_agent_provider_plugin_id=(
            row["conversation_authority_agent_provider_plugin_id"]
        ),
        web_presenter_session_id=row["web_presenter_session_id"],
    )


def _session_from_row(row: sqlite3.Row) -> AgentSessionRecord:
    return AgentSessionRecord(
        conversation_id=row["conversation_id"],
        source_event_id=row["source_event_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        turn_count=row["turn_count"],
        first_submitted_content_object_id=row["first_submitted_content_object_id"],
        latest_turn_id=row["latest_turn_id"],
        latest_turn_state=row["latest_turn_state"],
        active_turn_id=row["active_turn_id"],
        active_turn_state=row["active_turn_state"],
        title_override=row["title_override"],
        archived=bool(row["archived"]),
        session_revision=row["session_revision"],
        metadata_event_id=row["metadata_event_id"],
        metadata_event_sequence=row["metadata_event_sequence"],
    )


def _validate_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 101:
        raise AgentSessionTurnValidationError("turn limit must be between 1 and 101.")


_PROJECTION_RECORD = SQLiteAgentSessionTurnStore._record_from_row
