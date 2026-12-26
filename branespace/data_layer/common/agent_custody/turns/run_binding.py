"""Function-tool turn consent, bounded Run lookup and binding in an admitted session."""

from contextlib import closing
from importlib import import_module

from branespace.data_layer.common.agent_custody.turns.consent_reads import read_turn_consent
from branespace.data_layer.common.transactions.phase import read_observed_record, repository_write
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def input_run_turn_query(dialect):
    from .graph import _Native

    native = _Native(dialect)
    run, pattern = native.bind("input_run"), native.bind("input_turn_pattern")
    if dialect == "sqlite":
        identity = "json_extract(payload_json,'$.turn_id')"
        match = f"json_extract(payload_json,'$.run_id')={run}"
    elif dialect == "postgresql":
        identity = """(payload_json::jsonb->>'turn_id') COLLATE "C" """
        match = f"""(payload_json::jsonb->>'run_id') COLLATE "C"={run}"""
    else:
        events = import_module(f"branespace.data_layer.{dialect}.database.event_queries")
        identity = events.identity_key("turn_id")
        # The Oracle run ID is a validated UUID. Its indexed candidate filter
        # retains ambiguous rows and still applies the exact JSON predicate.
        match = (events.execution_identity_match if dialect == "oracle" else events.identity_match)(
            "run_id", "input_run"
        )
    return (
        f"SELECT turn_id FROM {native.table('conversation_agent_turns')} WHERE run_id={run} UNION "
        f"SELECT {identity} FROM {native.table('events')} WHERE event_type LIKE {pattern} AND {match}"
    )


def run_turn_sources(*, dialect, job_id, run_id):
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Unsupported Run-to-turn adapter.")
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: f"%({name})s")
    )

    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    def limited(query):
        if dialect == "sqlserver":
            return query.replace("SELECT DISTINCT ", "SELECT DISTINCT TOP (2) ", 1)
        return query + (" FETCH FIRST 2 ROWS ONLY" if dialect == "oracle" else " LIMIT 2")

    parameters = {
        "rt_job": validate_uuid("job_id", job_id),
        "rt_run": validate_uuid("run_id", run_id),
        "rt_relation": CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    }
    parameters.update({f"rt_kind{i}": kind for i, kind in enumerate(TURN_EVENT_TYPES)})
    kinds = ",".join(bind(f"rt_kind{i}") for i in range(len(TURN_EVENT_TYPES)))
    queries = [
        limited(
            f"SELECT DISTINCT turn_id FROM {table('conversation_agent_turns')} "
            f"WHERE job_id={bind('rt_job')} OR run_id={bind('rt_run')}"
        )
    ]
    for field, parameter in (("job_id", "rt_job"), ("run_id", "rt_run")):
        if dialect == "sqlite":
            identity = "json_extract(payload_json,'$.turn_id')"
            predicate = f"json_extract(payload_json,'$.{field}')={bind(parameter)}"
        elif dialect == "postgresql":
            identity = "(payload_json::jsonb->>'turn_id') COLLATE \"C\""
            expression = f"(payload_json::jsonb->>'{field}')"
            indexed = expression + (' COLLATE "C"' if field == "job_id" else "")
            predicate = (
                f"{indexed}={bind(parameter)} AND "
                f"jsonb_typeof(payload_json::jsonb->'{field}')='string' AND "
                f'{expression} COLLATE "C"={bind(parameter)}'
            )
        else:
            native = _Native(dialect)
            identity = native.identity("turn_id").replace("e.payload_json", "payload_json")
            predicate = (
                native.match(field, value=bind(parameter))
                .replace("e.payload_json", "payload_json")
                .replace("e.correlation_", "correlation_")
            )
        queries.append(
            limited(
                f"SELECT DISTINCT {identity} AS turn_id FROM {table('events')} "
                f"WHERE {predicate} AND event_type IN ({kinds})"
            )
        )
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    queries.append(
        limited(
            f"SELECT DISTINCT turn.target_id AS turn_id FROM {table('relation_participants')} target "
            f"{join} {table('relations')} relation ON relation.id=target.relation_id "
            f"{join} {table('relation_participants')} turn ON turn.relation_id=relation.id "
            f"WHERE relation.relation_type={bind('rt_relation')} AND turn.role='turn' "
            "AND turn.target_type='brane' AND "
            f"((target.role='job' AND target.target_type='job' AND target.target_id={bind('rt_job')}) "
            f"OR (target.role='run' AND target.target_type='run' AND target.target_id={bind('rt_run')}))"
        )
    )
    ctes = [f"run_turn_source{i} AS ({query})" for i, query in enumerate(queries)]
    return ctes, parameters


def run_turn_query(*, dialect, job_id, run_id):
    ctes, parameters = run_turn_sources(dialect=dialect, job_id=job_id, run_id=run_id)
    return (
        "WITH "
        + ",".join(ctes)
        + " "
        + " UNION ALL ".join(f"SELECT turn_id FROM run_turn_source{i}" for i in range(len(ctes)))
    ), parameters


def read_run_turn_id(connection, *, dialect, job_id, run_id):
    sql, parameters = run_turn_query(dialect=dialect, job_id=job_id, run_id=run_id)
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(sql, parameters)) as cursor:
            rows = cursor.fetchall()
    else:
        rows = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
            connection,
            sql,
            parameters,
        )
    identities = {row["turn_id"] for row in rows}
    if len(identities) > 1:
        raise ValueError("function_tool_turn_join_not_unique")
    return None if not identities else validate_uuid("turn_id", identities.pop())


def consent_facts(self, turn_id, *, caller_session):
    return read_turn_consent(self, turn_id, caller_session=caller_session)


def consent_facts_for_claim(self, turn_id, *, caller_session, claimed, grants=()):
    return read_turn_consent(
        self, turn_id, caller_session=caller_session, hint=claimed, grants=grants
    )


def observed_context_selection(self, turn_id, *, caller_session):
    from .consent_reads import observed_context_selection as read_selection

    return read_selection(self, caller_session, turn_id)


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


def for_run(self, *, job_id, run_id):
    job_id, run_id = validate_uuid("job_id", job_id), validate_uuid("run_id", run_id)
    self._require_participants()
    return read_observed_record(
        self,
        participant="function_tool_turns",
        key=("for_run", job_id, run_id),
        read=lambda: self._for_run(job_id=job_id, run_id=run_id),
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
        or (value["execution_profile"] != expected.execution_profile)
        or (type(event_sequence) is not int)
        or (event_sequence <= expected.latest_event_sequence)
        or (self._turns._projection(expected.turn_id) != expected)
        or any(
            getattr(expected, key) is not None
            for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id")
        )
    ):
        raise AgentSessionTurnValidationError("function-tool turn binding is not current.")
    with repository_write(
        self, scope, history_unchanged=expected.state is AgentSessionTurnState.RUNNING
    ):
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
