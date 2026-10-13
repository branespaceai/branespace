"""Bounded native facts and exact writer custody for conversation/Run binding."""

from branespace.data_layer.postgresql.runtime.history import history_snapshot
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.ports.agents.personal_turns import FunctionToolTurnRows
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_RELATIONS = (
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
)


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
            lifecycle = self._events_for("turn_id", turn_id, TURN_EVENT_TYPES, 6)
            if turn is None and not lifecycle:
                return None
            if turn is None or not 1 <= len(lifecycle) <= 5:
                raise ValueError("function_tool_turn_history_invalid")
            self._turns._history.require_fact_history(
                current.identity.history_id,
                lifecycle[0].sequence,
                last_sequence=lifecycle[-1].sequence,
            )
            brane = self._branes.get_brane(turn_id)
            if brane is None:
                raise ValueError("function_tool_turn_brane_missing")
            brane_event = self._creation(brane, BRANE_CREATED_EVENT_TYPE, "brane_id")
            relations = self._relations.list_relations_for_target_by_types(
                target_type="brane", target_id=turn_id, relation_types=_RELATIONS, limit=5
            )
            relation_events = tuple(
                self._creation(record, RELATION_CREATED_EVENT_TYPE, "relation_id")
                for record in relations
            )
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
                turn, brane, brane_event, lifecycle, relations, relation_events, challenge
            )

    def for_run(self, *, job_id, run_id):
        job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
        with history_snapshot(self._connection):
            self._require_participants()
            projected = self._connection.execute(
                "SELECT turn_id FROM conversation_agent_turns "
                "WHERE job_id = %s OR run_id = %s LIMIT 2",
                (job_id, run_id),
            ).fetchall()
            canonical = []
            # Separate point lookups retain each existing expression index.
            # The run index uses the database collation; the additional C
            # predicate enforces exact identity even with a broader collation.
            for field, identity in (("job_id", job_id), ("run_id", run_id)):
                expression = f"(payload_json::jsonb->>'{field}')"
                indexed = expression + (' COLLATE "C"' if field == "job_id" else "")
                canonical.extend(
                    self._connection.execute(
                        """SELECT DISTINCT (payload_json::jsonb->>'turn_id') COLLATE "C" AS turn_id """
                        f"FROM events WHERE {indexed} = %s AND "
                        f"jsonb_typeof(payload_json::jsonb->'{field}') = 'string' "
                        f'AND {expression} COLLATE "C" = %s AND event_type = ANY(%s) LIMIT 2',
                        (identity, identity, list(TURN_EVENT_TYPES)),
                    ).fetchall()
                )
            related = self._connection.execute(
                "SELECT DISTINCT turn.target_id AS turn_id FROM relations AS relation "
                "JOIN relation_participants AS turn ON turn.relation_id = relation.id "
                "JOIN relation_participants AS target ON target.relation_id = relation.id "
                "WHERE relation.relation_type = %s AND turn.role = 'turn' "
                "AND turn.target_type = 'brane' AND "
                "((target.role = 'job' AND target.target_type = 'job' AND target.target_id = %s) "
                "OR (target.role = 'run' AND target.target_type = 'run' AND target.target_id = %s)) "
                "LIMIT 2",
                (CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE, job_id, run_id),
            ).fetchall()
            identities = {row["turn_id"] for row in (*projected, *canonical, *related)}
            if len(identities) > 1:
                raise ValueError("function_tool_turn_join_not_unique")
            return None if not identities else self.by_id(identities.pop())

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

    def _creation(self, record, event_type, field):
        facts = self._events_for(field, record.id, (event_type,), 2)
        if len(facts) != 1 or facts[0].id != record.source_event_id:
            raise ValueError("function_tool_turn_creation_not_unique")
        return facts[0]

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
