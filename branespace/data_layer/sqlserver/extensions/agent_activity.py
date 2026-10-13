"""Selected lifecycle activity with canonical closure and projection agreement."""

from branespace.data_layer.sqlserver.database.event_queries import identity_key, identity_match
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import _event as event_from_row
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


class SQLServerPluginLifecycleActivityReader:
    """An occasional lifecycle-change fence, never a worker polling/claim API."""

    def __init__(self, connection, transactions, *, turns, history, expected_history=None):
        self._connection, self._transactions = (connection, transactions)
        self._turns, self._history, self._expected_history = (turns, history, expected_history)

    def has_pending_agent_activity(self) -> bool:
        for participant in (self._turns, self._history):
            if (
                participant._connection is not self._connection
                or getattr(participant, "_transactions", self._transactions)
                is not self._transactions
            ):
                raise TransactionScopeError("Lifecycle activity belongs to another session.")
        with self._transactions.coherent_read():
            current = self._history.require_current(self._expected_history)
            if (
                native_row(
                    self._connection,
                    (
                        "SELECT TOP (1) 1 FROM conversation_agent_turns WHERE state IN "
                        "('queued','running','cancellation_requested') "
                    ),
                )
                is not None
            ):
                return True
            cursor = ""
            while rows := self._candidates(cursor):
                for row in rows:
                    cursor = validate_uuid("turn_id", row["turn_id"])
                    projected = native_row(
                        self._connection,
                        "SELECT 1 FROM conversation_agent_turns WHERE turn_id = %(identity)s",
                        {"identity": cursor},
                    )
                    record = self._turns.get(cursor) if projected is not None else None
                    if projected is not None and record is None:
                        raise AgentSessionTurnValidationError(
                            "Lifecycle turn projection disappeared."
                        )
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
        parameters = {f"kind{i}": kind for i, kind in enumerate(TURN_EVENT_TYPES)}
        placeholders = ",".join(f"%({name})s" for name in parameters)
        return tuple(
            event_from_row(record)
            for record in native_rows(
                self._connection,
                (
                    f"SELECT * FROM events WHERE "
                    f"{identity_match('turn_id', 'identity')}"
                    f" AND event_type IN ("
                    f"{placeholders}"
                    f") ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 9 ROWS ONLY"
                ),
                parameters | {"identity": turn_id},
            )
        )

    def _candidates(self, cursor):
        parameters = {f"kind{i}": kind for i, kind in enumerate(TURN_EVENT_TYPES)}
        placeholders = ",".join(f"%({name})s" for name in parameters)
        return native_rows(
            self._connection,
            (
                f"WITH candidates AS (SELECT "
                f"{identity_key('turn_id')}"
                f" AS turn_id FROM events WHERE event_type IN ("
                f"{placeholders}"
                f") UNION SELECT turn_id FROM conversation_agent_turns) SELECT turn_id FROM "
                f"candidates WHERE %(after_id)s IS NULL OR turn_id>%(after_id)s OR turn_id IS "
                f"NULL ORDER BY turn_id OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY"
            ),
            parameters | {"after_id": cursor or None},
        )
