"""Native bounded candidates for the local Profile debugger."""

from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.tools.inspection import ProfileRunLink

_PROFILE_RUNS = (
    "SELECT t.turn_id, COALESCE(t.job_id, d.job_id) AS job_id,\n    COALESCE(t.run_id, "
    "d.run_id) AS run_id FROM conversation_agent_turns t\n    LEFT JOIN command_idempotency i "
    "ON t.job_id IS NULL\n        AND t.command_origin = 'local.http' AND t.state != "
    "'queued'\n        AND i.idempotency_key = 'conversation-turn-' || t.turn_id\n        AND "
    "DBMS_LOB.COMPARE(i.command_name, 'kernel.agent_runs.invoke')=0 AND "
    "DBMS_LOB.COMPARE(i.command_origin, 'local.http')=0\n        AND "
    "DBMS_LOB.COMPARE(i.authority_scope,:authority_scope)=0\n        AND i.profile_namespace "
    "= 'agent.run.sequential.trusted_host.v1'\n        AND i.caller_plugin_id IS NULL AND "
    "i.capability_name IS NULL AND i.requested_provider_id IS NULL\n    LEFT JOIN "
    "agent_run_sequential_delegations d ON "
    "DBMS_LOB.COMPARE(i.invocation_id,d.invocation_id)=0\n"
)


class OracleProfileHistoryReader:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = (connection, transactions)

    def _require_snapshot(self, preset_id):
        validate_preset_id(preset_id)
        self._transactions.require_readable(self._connection)

    def recent_runs(self, *, preset_id, authority_scope, limit=20):
        self._require_snapshot(preset_id)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("agent_debug_history_limit_invalid")
        rows = native_rows(
            self._connection,
            _PROFILE_RUNS
            + (
                "WHERE t.preset_id = :preset_id\n                AND COALESCE(t.job_id, d.job_id) IS NOT "
                "NULL\n                AND COALESCE(t.run_id, d.run_id) IS NOT NULL\n                ORDER "
                "BY t.accepted_event_sequence DESC FETCH FIRST :limit ROWS ONLY"
            ),
            {"preset_id": preset_id, "authority_scope": authority_scope, "limit": limit},
            clob_parameters=("authority_scope",),
        )
        return tuple(_link(row) for row in rows)

    def for_model_move(self, *, preset_id, move_id, authority_scope):
        self._require_snapshot(preset_id)
        require_correlation_id(move_id)
        rows = native_rows(
            self._connection,
            _PROFILE_RUNS
            + (
                "JOIN moves m ON m.run_id = COALESCE(t.run_id, d.run_id)\n               WHERE "
                "t.preset_id = :preset_id AND m.id = :move_id FETCH FIRST 2 ROWS ONLY"
            ),
            {"preset_id": preset_id, "move_id": move_id, "authority_scope": authority_scope},
            clob_parameters=("authority_scope",),
        )
        if len(rows) > 1:
            raise ValueError("agent_debug_history_join_invalid")
        return None if not rows else _link(rows[0])


def _link(row):
    return ProfileRunLink(row["turn_id"], row["job_id"], row["run_id"])
