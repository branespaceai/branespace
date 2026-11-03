"""Read durable agent activity for local plugin lifecycle admission."""

from contextlib import closing, nullcontext
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.sessions.personal_turns import (
    ACTIVE_TURN_EVENTS,
    TURN_EVENT_TYPES,
    require_terminal_turn_event_facts,
    require_turn_facts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def has_pending_agent_activity(database: Path) -> bool:
    # A submitted turn owns activity before its Run exists and through response
    # construction/Memory settlement after the Run itself becomes terminal.
    # Direct Runs are covered by the host counter, not historical Run rows: an
    # interrupted Run may remain nonterminal as failure evidence after restart.
    with closing(connect_readonly_database(database)) as connection:
        return (
            connection.execute(
                """SELECT 1 FROM conversation_agent_turns
               WHERE state IN ('queued', 'running', 'cancellation_requested')
               LIMIT 1""",
            ).fetchone()
            is not None
        )


class SQLitePluginLifecycleActivityReader:
    """An occasional lifecycle-change fence, never a worker polling/claim API."""

    def __init__(self, connection, transactions, *, turns, history, expected_history=None):
        self._connection, self._transactions = connection, transactions
        self._turns, self._history, self._expected_history = turns, history, expected_history

    def has_pending_agent_activity(self) -> bool:
        for participant in (self._turns, self._history):
            if (
                participant._connection is not self._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Lifecycle activity belongs to another session.")
        with (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        ):
            current = self._history.require_current(self._expected_history)
            if (
                self._connection.execute(
                    "SELECT 1 FROM conversation_agent_turns "
                    "WHERE state IN ('queued','running','cancellation_requested') LIMIT 1"
                ).fetchone()
                is not None
            ):
                return True
            cursor = ""
            while rows := self._candidates(cursor):
                for row in rows:
                    cursor = validate_uuid("turn_id", row["turn_id"])
                    record = self._turns.get(cursor)
                    events = self._facts(cursor)
                    if not events:
                        raise AgentSessionTurnValidationError(
                            "Lifecycle activity has no canonical turn evidence."
                        )
                    if events[-1].event_type in ACTIVE_TURN_EVENTS:
                        return True
                    managed = (
                        require_terminal_turn_event_facts(events)
                        if record is None
                        else require_turn_facts(record, events)
                    )
                    history_id = (
                        current.identity.history_id if managed is None else managed.history_id
                    )
                    if managed is not None and managed.store_id != current.identity.store_id:
                        raise AgentSessionTurnValidationError(
                            "Lifecycle activity belongs to another store."
                        )
                    self._history.require_fact_history(
                        history_id, events[0].sequence, last_sequence=events[-1].sequence
                    )
                    if record is not None and record.state.value in {
                        "queued",
                        "running",
                        "cancellation_requested",
                    }:
                        return True
            return False

    def _facts(self, turn_id):
        placeholders = ",".join("?" for _ in TURN_EVENT_TYPES)
        return tuple(
            event_from_row(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE json_extract(payload_json, '$.turn_id') = ? "
                f"AND event_type IN ({placeholders}) ORDER BY sequence LIMIT 9",
                (turn_id, *TURN_EVENT_TYPES),
            ).fetchall()
        )

    def _candidates(self, cursor):
        placeholders = ",".join("?" for _ in TURN_EVENT_TYPES)
        return self._connection.execute(
            "WITH candidates AS (SELECT json_extract(payload_json, '$.turn_id') AS turn_id "
            f"FROM events WHERE event_type IN ({placeholders}) "
            "UNION SELECT turn_id FROM conversation_agent_turns) "
            "SELECT turn_id FROM candidates WHERE turn_id > ? OR typeof(turn_id) != 'text' "
            "OR turn_id IS NULL OR turn_id = '' "
            "ORDER BY turn_id LIMIT 100",
            (*TURN_EVENT_TYPES, cursor),
        ).fetchall()
