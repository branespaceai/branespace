"""Native owner facts for the admitted personal work projection."""

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.runtime import background_work
from branespace.data_layer.common.runtime.background_work import (
    collect_work_sources,
    require_work_owner,
    validate_work_limit,
)
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkSnapshot,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_MEMBERS = """WITH active_jobs AS (
    SELECT id, created_at FROM jobs WHERE state IN ('queued','running')
), early_turn_jobs AS (
    SELECT t.turn_id, j.id AS job_id
    FROM conversation_agent_turns t
    JOIN command_idempotency i ON i.idempotency_key = 'conversation-turn-' || t.turn_id
    JOIN agent_run_sequential_delegations d ON d.invocation_id = i.invocation_id
    JOIN jobs j ON j.id = d.job_id AND j.job_type = 'agent.run.v1'
    WHERE t.job_id IS NULL AND t.state != 'queued'
      AND (t.state IN ('running','cancellation_requested') OR j.state IN ('queued','running'))
      AND i.command_name = 'kernel.agent_runs.invoke'
      AND i.command_origin = 'local.http' AND t.command_origin = 'local.http'
      AND i.authority_scope = %(authority_scope)s
      AND i.profile_namespace = 'agent.run.sequential.trusted_host.v1'
      AND i.caller_plugin_id = '' AND i.capability_name = '' AND i.requested_provider_id = ''
      AND i.invocation_id != ''
), turn_work_links AS (
    SELECT turn_id, job_id FROM conversation_agent_turns
      WHERE job_id IS NOT NULL AND state IN ('queued','running','cancellation_requested')
    UNION
    SELECT t.turn_id, t.job_id FROM active_jobs j
      JOIN conversation_agent_turns t ON t.job_id=j.id
    UNION ALL SELECT turn_id, job_id FROM early_turn_jobs
), eligible_turns AS (
    SELECT turn_id FROM conversation_agent_turns
      WHERE state IN ('queued','running','cancellation_requested')
    UNION
    SELECT t.turn_id FROM turn_work_links t JOIN active_jobs j ON j.id=t.job_id
), members AS (
    SELECT 'turn:' || t.turn_id AS item_key, t.created_at, t.turn_id, l.job_id
    FROM eligible_turns e JOIN conversation_agent_turns t ON t.turn_id=e.turn_id
    LEFT JOIN turn_work_links l ON l.turn_id=t.turn_id
    UNION ALL
    SELECT 'job:' || j.id, j.created_at, NULL, j.id FROM active_jobs j
    WHERE NOT EXISTS (SELECT 1 FROM turn_work_links t WHERE t.job_id=j.id)
)
"""


class PostgreSQLBackgroundWorkReader:
    __init__ = background_work.__init__

    def read_snapshot(self, *, limit, after, authority_scope):
        validate_work_limit(limit)
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise TransactionScopeError("Work inspection requires the selected snapshot.")
        identity = require_work_owner(self)
        parameters = {
            "authority_scope": authority_scope,
            "principal_id": identity.principal_id,
            "private_space_id": identity.private_space_id,
        }
        # This is a personal view, never an administrator's inventory of private
        # managed users. Reject mixed ownership before producing counts or pages.
        foreign = self._connection.execute(
            _MEMBERS
            + """SELECT 1 FROM members m
            JOIN conversation_agent_turns t ON t.turn_id=m.turn_id
            WHERE t.command_origin NOT IN ('local.cli','local.http','remote.channel') OR NOT EXISTS (
              SELECT 1 FROM resource_ownerships o WHERE o.resource_id=t.conversation_id
                AND o.principal_id=%(principal_id)s
                AND o.private_space_id=%(private_space_id)s) LIMIT 1""",
            parameters,
        ).fetchone()
        if foreign is not None:
            raise ValueError("Native work scope is unavailable.")
        duplicate = self._connection.execute(
            _MEMBERS
            + """SELECT t.job_id FROM turn_work_links t
            JOIN (SELECT DISTINCT job_id FROM members WHERE job_id IS NOT NULL) m
              ON m.job_id=t.job_id GROUP BY t.job_id HAVING count(*)>1
            UNION ALL
            SELECT t.job_id FROM conversation_agent_turns t
            JOIN (SELECT DISTINCT job_id FROM members WHERE job_id IS NOT NULL) m
              ON m.job_id=t.job_id GROUP BY t.job_id HAVING count(*)>1
            UNION ALL SELECT turn_id FROM members WHERE turn_id IS NOT NULL
              GROUP BY turn_id HAVING count(*)>1 LIMIT 1""",
            parameters,
        ).fetchone()
        if duplicate is not None:
            raise ValueError("Ambiguous work owner linkage.")
        total = self._connection.execute(
            _MEMBERS + "SELECT count(*) AS count FROM members", parameters
        ).fetchone()["count"]
        predicate = (
            ""
            if after is None
            else " WHERE (created_at,item_key)>(%(after_created)s,%(after_key)s)"
        )
        if after is not None:
            parameters.update(after_created=after[0], after_key=after[1])
        parameters["limit"] = limit + 1
        rows = self._connection.execute(
            _MEMBERS
            + "SELECT * FROM members"
            + predicate
            + " ORDER BY created_at,item_key LIMIT %(limit)s",
            parameters,
        ).fetchall()
        sources = collect_work_sources(
            self, rows, limit=limit, identity=identity, authority_scope=authority_scope
        )
        observed = self._connection.execute(
            "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS stamp"
        ).fetchone()["stamp"]
        return BackgroundWorkSnapshot(sources, total, len(rows) > limit, observed)

    _read_source = background_work._read_source
    _read_early_run = background_work._read_early_run
