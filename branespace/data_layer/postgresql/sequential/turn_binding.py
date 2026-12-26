"""Bounded native facts and exact writer custody for conversation/Run binding."""

from branespace.data_layer.common.agent_custody.turns import run_binding
from branespace.data_layer.common.agent_custody.turns.function_reads import read_function_turn
from branespace.data_layer.common.agent_custody.turns.run_binding import read_run_turn_id
from branespace.data_layer.postgresql.runtime.history import history_snapshot
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    validate_uuid,
)


class PostgreSQLFunctionToolTurnStore:
    def __init__(
        self,
        connection,
        transactions,
        *,
        turns,
        events,
        branes,
        relations,
        challenges,
        consent_reader=None,
    ):
        self._connection, self._transactions = connection, transactions
        self._turns, self._events = turns, events
        self._branes, self._relations, self._challenges = branes, relations, challenges

        self._consent_reader = consent_reader

    _require_participants = run_binding._require_participants

    consent_facts = run_binding.consent_facts
    consent_facts_for_claim = run_binding.consent_facts_for_claim

    def by_id(self, turn_id):
        turn_id = validate_uuid("turn_id", turn_id)
        with history_snapshot(self._connection):
            current = self._require_participants()
            return read_function_turn(
                self._connection,
                dialect="postgresql",
                turn_id=turn_id,
                turns=self._turns,
                current=current,
            )

    for_run = run_binding.for_run

    def _for_run(self, *, job_id, run_id):
        job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
        with history_snapshot(self._connection):
            self._require_participants()
            identity = read_run_turn_id(
                self._connection,
                dialect="postgresql",
                job_id=job_id,
                run_id=run_id,
            )
            return None if identity is None else self.by_id(identity)

    observed_context_selection = run_binding.observed_context_selection

    def context_events(self, turn_id):
        with history_snapshot(self._connection):
            self._require_participants()
            return self._events_for(
                "turn_id",
                validate_uuid("turn_id", turn_id),
                (AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,),
                2,
            )

    def _events_for(self, field, identity, types, limit):
        if field not in {"turn_id", "brane_id", "relation_id"}:
            raise ValueError
        return tuple(
            _event(row)
            for row in self._connection.execute(
                "SELECT * FROM events WHERE event_type = ANY(%s) "
                f"AND jsonb_typeof(payload_json::jsonb->'{field}') = 'string' "
                f"AND (payload_json::jsonb->>'{field}') COLLATE \"C\" = %s ORDER BY sequence LIMIT %s",
                (list(types), identity, limit),
            ).fetchall()
        )

    mark_run_bound = run_binding.mark_run_bound
