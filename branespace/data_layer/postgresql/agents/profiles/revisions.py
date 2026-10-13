"""Exact canonical nonterminal-use fence for saved sequential preset revisions."""

from contextlib import nullcontext

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.substrate.events import _event as event_from_row
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.personal_turns import (
    TURN_EVENT_TYPES,
    require_terminal_turn_event_facts,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLSequentialPresetRevisionUse:
    def __init__(self, connection, transactions, *, turns, history, expected_history=None):
        self._connection, self._transactions = connection, transactions
        self._turns, self._history, self._expected_history = turns, history, expected_history

    def has_nonterminal_for_preset_revision(self, *, preset_id, preset_revision):
        preset_id, preset_revision = (
            validate_preset_id(preset_id),
            validate_preset_revision(preset_revision),
        )
        for participant in (self._turns, self._history):
            if (
                participant._connection is not self._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Preset revision fence belongs to another session.")
        with (
            postgresql_read_snapshot(self._connection)
            if self._connection.info.transaction_status == TransactionStatus.IDLE
            else nullcontext()
        ):
            current = self._history.require_current(self._expected_history)
            used = False
            cursor = ""
            while True:
                rows = self._candidates(preset_id, preset_revision, cursor)
                if not rows:
                    return used
                for row in rows:
                    cursor = validate_uuid("turn_id", row["turn_id"])
                    projected = self._connection.execute(
                        "SELECT 1 FROM conversation_agent_turns WHERE turn_id=%s", (cursor,)
                    ).fetchone()
                    record = None if projected is None else self._turns.get(cursor)
                    if projected is not None and record is None:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use has no current turn projection."
                        )
                    events = self._facts(cursor)
                    if not events:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use has no canonical turn evidence."
                        )
                    managed = (
                        require_terminal_turn_event_facts(
                            events, preset_id=preset_id, preset_revision=preset_revision
                        )
                        if record is None
                        else require_turn_facts(record, events)
                    )
                    history_id = (
                        current.identity.history_id if managed is None else managed.history_id
                    )
                    if managed is not None and managed.store_id != current.identity.store_id:
                        raise AgentSessionTurnValidationError(
                            "Preset revision use belongs to another store."
                        )
                    self._history.require_fact_history(
                        history_id, events[0].sequence, last_sequence=events[-1].sequence
                    )
                    if (
                        record is not None
                        and history_id == current.history_id
                        and record.selection.preset_id == preset_id
                        and record.selection.preset_revision == preset_revision
                        and record.state.value in {"queued", "running", "cancellation_requested"}
                    ):
                        used = True

    def _facts(self, turn_id):
        placeholders = ",".join("%s" for _ in TURN_EVENT_TYPES)
        return tuple(
            event_from_row(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE (payload_json::jsonb->>'turn_id') COLLATE \"C\" = %s "
                f"AND event_type IN ({placeholders}) ORDER BY sequence LIMIT 9",
                (turn_id, *TURN_EVENT_TYPES),
            ).fetchall()
        )

    def _candidates(self, preset_id, preset_revision, cursor):
        return self._connection.execute(
            "WITH accepted AS (SELECT (payload_json::jsonb->>'turn_id') COLLATE \"C\" AS turn_id "
            "FROM events WHERE event_type='kernel.conversation.turn.accepted' "
            "AND (payload_json::jsonb->>'preset_id') COLLATE \"C\"=%s "
            "AND (payload_json::jsonb->>'preset_revision') COLLATE \"C\"=%s), "
            "candidates AS (SELECT turn_id FROM accepted UNION SELECT turn_id FROM conversation_agent_turns "
            "WHERE preset_id=%s AND preset_revision=%s AND state IN ('queued','running','cancellation_requested')) "
            "SELECT turn_id FROM candidates WHERE turn_id>%s OR turn_id IS NULL OR turn_id='' "
            "ORDER BY turn_id LIMIT 100",
            (preset_id, preset_revision, preset_id, preset_revision, cursor),
        ).fetchall()
