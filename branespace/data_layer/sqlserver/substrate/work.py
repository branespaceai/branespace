"""Native owner facts for the admitted personal work projection."""

from branespace.data_layer.common.runtime import background_work
from branespace.data_layer.common.runtime.background_work import (
    collect_work_sources,
    require_work_owner,
    validate_work_limit,
)
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkSnapshot,
)

_MEMBERS = (
    "WITH active_jobs AS (\n    SELECT id, created_at FROM jobs WHERE state IN "
    "('queued','running')\n), early_turn_jobs AS (\n    SELECT t.turn_id, j.id AS job_id\n    "
    "FROM conversation_agent_turns t\n    JOIN command_idempotency i ON i.idempotency_key = "
    "'conversation-turn-' + t.turn_id\n    JOIN agent_run_sequential_delegations d ON (CASE "
    "WHEN CONVERT(varbinary(max),i.invocation_id)=CONVERT(varbinary(max),d.invocation_id) "
    "THEN 0 WHEN i.invocation_id IS NULL OR d.invocation_id IS NULL THEN NULL ELSE 1 "
    "END)=0\n    JOIN jobs j ON j.id = d.job_id AND (CASE WHEN "
    "CONVERT(varbinary(max),j.job_type)=CONVERT(varbinary(max),N'agent.run.v1') THEN 0 "
    "WHEN j.job_type IS NULL OR 'agent.run.v1' IS NULL THEN NULL ELSE 1 END)=0\n    WHERE "
    "t.job_id IS NULL AND t.state != 'queued'\n      AND (t.state IN "
    "('running','cancellation_requested') OR j.state IN ('queued','running'))\n      AND "
    "(CASE WHEN CONVERT(varbinary(max),i.command_name)=CONVERT(varbinary(max),N'kernel.agen"
    "t_runs.invoke') THEN 0 WHEN i.command_name IS NULL OR 'kernel.agent_runs.invoke' IS "
    "NULL THEN NULL ELSE 1 END)=0\n      AND (CASE WHEN "
    "CONVERT(varbinary(max),i.command_origin)=CONVERT(varbinary(max),N'local.http') THEN 0 "
    "WHEN i.command_origin IS NULL OR 'local.http' IS NULL THEN NULL ELSE 1 END)=0 AND "
    "t.command_origin = 'local.http'\n      AND (CASE WHEN "
    "CONVERT(varbinary(max),i.authority_scope)=CONVERT(varbinary(max),%(authority_scope)s) "
    "THEN 0 WHEN i.authority_scope IS NULL OR %(authority_scope)s IS NULL THEN NULL ELSE 1 "
    "END)=0\n      AND i.profile_namespace = 'agent.run.sequential.trusted_host.v1'\n      "
    "AND i.caller_plugin_id IS NULL AND i.capability_name IS NULL AND "
    "i.requested_provider_id IS NULL\n      AND i.invocation_id IS NOT NULL\n), "
    "turn_work_links AS (\n    SELECT turn_id, job_id FROM conversation_agent_turns\n      "
    "WHERE job_id IS NOT NULL AND state IN ('queued','running','cancellation_requested')\n  "
    "  UNION\n    SELECT t.turn_id, t.job_id FROM active_jobs j\n      JOIN "
    "conversation_agent_turns t ON t.job_id=j.id\n    UNION ALL SELECT turn_id, job_id FROM "
    "early_turn_jobs\n), eligible_turns AS (\n    SELECT turn_id FROM "
    "conversation_agent_turns\n      WHERE state IN "
    "('queued','running','cancellation_requested')\n    UNION\n    SELECT t.turn_id FROM "
    "turn_work_links t JOIN active_jobs j ON j.id=t.job_id\n), members AS (\n    SELECT "
    "'turn:' + t.turn_id AS item_key, t.created_at, t.turn_id, l.job_id\n    FROM "
    "eligible_turns e JOIN conversation_agent_turns t ON t.turn_id=e.turn_id\n    LEFT JOIN "
    "turn_work_links l ON l.turn_id=t.turn_id\n    UNION ALL\n    SELECT 'job:' + j.id, "
    "j.created_at, NULL, j.id FROM active_jobs j\n    WHERE NOT EXISTS (SELECT 1 FROM "
    "turn_work_links t WHERE t.job_id=j.id)\n)\n"
)


class SQLServerBackgroundWorkReader:
    __init__ = background_work.__init__

    def read_snapshot(self, *, limit, after, authority_scope):
        validate_work_limit(limit)
        self._transactions.require_readable(self._connection)
        identity = require_work_owner(self)
        parameters = {
            "authority_scope": authority_scope,
            "principal_id": identity.principal_id,
            "private_space_id": identity.private_space_id,
        }
        foreign = native_row(
            self._connection,
            _MEMBERS
            + (
                "SELECT TOP (1) 1 FROM members m\n            JOIN conversation_agent_turns "
                "t ON t.turn_id=m.turn_id\n            WHERE t.command_origin NOT IN "
                "('local.cli','local.http','remote.channel') OR NOT EXISTS (\n              "
                "SELECT 1 FROM resource_ownerships o WHERE "
                "o.resource_id=t.conversation_id\n                AND "
                "o.principal_id=%(principal_id)s\n                AND "
                "o.private_space_id=%(private_space_id)s) "
            ),
            {
                "authority_scope": parameters["authority_scope"],
                "principal_id": parameters["principal_id"],
                "private_space_id": parameters["private_space_id"],
            },
        )
        if foreign is not None:
            raise ValueError("Native work scope is unavailable.")
        duplicate = native_row(
            self._connection,
            (
                f"{_MEMBERS}"
                f"SELECT t.job_id FROM turn_work_links t\n            JOIN (SELECT DISTINCT "
                f"job_id FROM members WHERE job_id IS NOT NULL) m\n              ON "
                f"m.job_id=t.job_id GROUP BY t.job_id HAVING count(*)>1\n            UNION ALL\n  "
                f"          SELECT t.job_id FROM conversation_agent_turns t\n            JOIN "
                f"(SELECT DISTINCT job_id FROM members WHERE job_id IS NOT NULL) m\n             "
                f" ON m.job_id=t.job_id GROUP BY t.job_id HAVING count(*)>1\n            UNION "
                f"ALL SELECT TOP (1) turn_id FROM members WHERE turn_id IS NOT NULL\n            "
                f"  GROUP BY turn_id HAVING count(*)>1 "
            ),
            {"authority_scope": parameters["authority_scope"]},
        )
        if duplicate is not None:
            raise ValueError("Ambiguous work owner linkage.")
        total = native_row(
            self._connection,
            _MEMBERS + "SELECT count(*) AS count FROM members",
            {"authority_scope": parameters["authority_scope"]},
        )["count"]
        predicate = (
            ""
            if after is None
            else " WHERE (created_at>%(after_created)s OR (created_at=%(after_created)s AND item_key>%(after_key)s))"
        )
        if after is not None:
            parameters.update(after_created=after[0], after_key=after[1])
        parameters["limit"] = limit + 1
        rows = native_rows(
            self._connection,
            (
                f"{_MEMBERS}"
                f"SELECT * FROM members"
                f"{predicate}"
                f" ORDER BY created_at,item_key OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY"
            ),
            {"authority_scope": authority_scope, "limit": limit + 1}
            | ({} if after is None else {"after_created": after[0], "after_key": after[1]}),
        )
        sources = collect_work_sources(
            self, rows, limit=limit, identity=identity, authority_scope=authority_scope
        )
        observed = native_row(
            self._connection,
            "SELECT CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z' AS stamp ",
        )["stamp"]
        return BackgroundWorkSnapshot(sources, total, len(rows) > limit, observed)

    _read_source = background_work._read_source
    _read_early_run = background_work._read_early_run
