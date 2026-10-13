"""Native bounded candidates for the local Profile debugger."""

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.inspection import ProfileRunLink

_PROFILE_RUNS = """SELECT t.turn_id, COALESCE(t.job_id, d.job_id) AS job_id,
    COALESCE(t.run_id, d.run_id) AS run_id FROM conversation_agent_turns t
    LEFT JOIN command_idempotency i ON t.job_id IS NULL
        AND t.command_origin = 'local.http' AND t.state != 'queued'
        AND i.idempotency_key = 'conversation-turn-' || t.turn_id
        AND i.command_name = 'kernel.agent_runs.invoke' AND i.command_origin = 'local.http'
        AND i.authority_scope = %(authority_scope)s
        AND i.profile_namespace = 'agent.run.sequential.trusted_host.v1'
        AND i.caller_plugin_id = '' AND i.capability_name = '' AND i.requested_provider_id = ''
    LEFT JOIN agent_run_sequential_delegations d ON d.invocation_id = i.invocation_id
"""


class PostgreSQLProfileHistoryReader:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def _require_snapshot(self, preset_id):
        validate_preset_id(preset_id)
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Profile history requires the selected snapshot.")
        with authority_snapshot(self._connection, self._transactions):
            pass

    def recent_runs(self, *, preset_id, authority_scope, limit=20):
        self._require_snapshot(preset_id)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("agent_debug_history_limit_invalid")
        rows = self._connection.execute(
            _PROFILE_RUNS
            + """WHERE t.preset_id = %(preset_id)s
                AND COALESCE(t.job_id, d.job_id) IS NOT NULL
                AND COALESCE(t.run_id, d.run_id) IS NOT NULL
                ORDER BY t.accepted_event_sequence DESC LIMIT %(limit)s""",
            {"preset_id": preset_id, "authority_scope": authority_scope, "limit": limit},
        ).fetchall()
        return tuple(_link(row) for row in rows)

    def for_model_move(self, *, preset_id, move_id, authority_scope):
        self._require_snapshot(preset_id)
        require_correlation_id(move_id)
        rows = self._connection.execute(
            _PROFILE_RUNS
            + """JOIN moves m ON m.run_id = COALESCE(t.run_id, d.run_id)
               WHERE t.preset_id = %(preset_id)s AND m.id = %(move_id)s LIMIT 2""",
            {"preset_id": preset_id, "move_id": move_id, "authority_scope": authority_scope},
        ).fetchall()
        if len(rows) > 1:
            raise ValueError("agent_debug_history_join_invalid")
        return None if not rows else _link(rows[0])


def _link(row):
    return ProfileRunLink(row["turn_id"], row["job_id"], row["run_id"])
