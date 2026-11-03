"""Bounded native facts and exact writer custody for conversation/Run binding."""

from branespace.data_layer.agent_custody.turns.graph import decode_turn_graph, read_turn_graph
from branespace.data_layer.agent_custody.turns.run_binding import read_run_turn_id
from branespace.data_layer.postgresql.runtime.history import history_snapshot
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.data_layer.transactions.phase import read_observed_record
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLFunctionToolTurnStore:
    def __init__(self, connection, transactions, *, turns, events, branes, relations, challenges):
        self._connection, self._transactions = connection, transactions
        self._turns, self._events = turns, events
        self._branes, self._relations, self._challenges = branes, relations, challenges

    def _require_participants(self):
        for participant in (
            self._turns,
            self._events,
            self._branes,
            self._relations,
            self._challenges,
        ):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError(
                    "Function-tool turn participant belongs to another session."
                )
        return self._turns._current_history()

    def by_id(self, turn_id):
        turn_id = validate_uuid("turn_id", turn_id)
        with history_snapshot(self._connection):
            current = self._require_participants()
            turn = self._turns.get(turn_id)
            graph = decode_turn_graph(read_turn_graph(self._connection,
                dialect="postgresql", turn_id=turn_id), dialect="postgresql")
            lifecycle = graph.lifecycle
            if turn is None and not lifecycle:
                return None
            if turn is None or not 1 <= len(lifecycle) <= 5:
                raise ValueError("function_tool_turn_history_invalid")
            self._turns._history.require_fact_history(
                current.identity.history_id,
                lifecycle[0].sequence,
                last_sequence=lifecycle[-1].sequence,
            )
            if graph.brane is None:
                raise ValueError("function_tool_turn_brane_missing")
            bound = tuple(
                event
                for event in lifecycle
                if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            )
            if len(bound) > 1:
                raise ValueError("function_tool_turn_binding_not_unique")
            challenge = (
                None
                if not bound
                else self._challenges.get(bound[0].payload["initial_challenge_id"])
            )
            return FunctionToolTurnRows(
                turn, graph.brane, graph.brane_event, lifecycle,
                graph.relations, graph.relation_events, challenge
            )

    def for_run(self, *, job_id, run_id):
        job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
        self._require_participants()
        return read_observed_record(
            self,
            participant="function_tool_turns",
            key=("for_run", job_id, run_id),
            read=lambda: self._for_run(job_id=job_id, run_id=run_id),
        )

    def _for_run(self, *, job_id, run_id):
        job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
        with history_snapshot(self._connection):
            self._require_participants()
            identity = read_run_turn_id(
                self._connection, dialect="postgresql", job_id=job_id, run_id=run_id,
            )
            return None if identity is None else self.by_id(identity)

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

    def mark_run_bound(self, *, scope, expected, payload, event_id, event_sequence, timestamp):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._require_participants()
        value = validate_function_tool_turn_run_bound(payload)
        event_id = validate_uuid("event_id", event_id)
        timestamp = validate_timestamp(timestamp)
        if (
            value["turn_id"] != expected.turn_id
            or value["previous_revision"] != expected.revision
            or value["generation_id"] != expected.claimed_generation_id
            or value["execution_profile"] != expected.execution_profile
            or type(event_sequence) is not int
            or event_sequence <= expected.latest_event_sequence
            or self._turns._projection(expected.turn_id) != expected
            or any(
                getattr(expected, key) is not None
                for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id")
            )
        ):
            raise AgentSessionTurnValidationError("function-tool turn binding is not current.")
        return self._turns._change(
            expected.turn_id,
            expected.revision,
            AgentSessionTurnState.RUNNING,
            agent_run_invocation_id=value["agent_run_invocation_id"],
            job_id=value["job_id"],
            run_id=value["run_id"],
            latest_event_id=event_id,
            latest_event_sequence=event_sequence,
            updated_at=timestamp,
            reason_code="agent_run_bound",
            reason="Core bound the approved Agent Run.",
        )
