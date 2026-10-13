"""Native owner facts for the admitted personal work projection."""

from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.notifications import (
    BackgroundWorkSnapshot,
    BackgroundWorkSource,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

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
    def __init__(
        self,
        connection,
        transactions,
        *,
        turns,
        runtime,
        identities,
        conversations,
        memory_authorizations,
        relevance_projections,
        idempotency,
        delegations,
    ):
        self._connection, self._transactions = (connection, transactions)
        self._turns, self._runtime = (turns, runtime)
        self._identities, self._conversations = (identities, conversations)
        self._memory_authorizations = memory_authorizations
        self._relevance_projections = relevance_projections
        self._idempotency, self._delegations = (idempotency, delegations)

    def read_snapshot(self, *, limit, after, authority_scope):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid work page limit.")
        self._transactions.require_readable(self._connection)
        for participant in (
            self._turns,
            self._runtime,
            self._identities,
            self._conversations,
            self._memory_authorizations,
            self._relevance_projections,
            self._idempotency,
            self._delegations,
        ):
            if participant._connection is not self._connection:
                raise TransactionScopeError("Work reader belongs to another session.")
        identity = self._identities.read()
        if identity is None:
            raise ValueError("Native work inspection requires its local owner.")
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
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        sources = tuple(self._read_source(row, principal, authority_scope) for row in rows[:limit])
        observed = native_row(
            self._connection,
            "SELECT CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z' AS stamp ",
        )["stamp"]
        return BackgroundWorkSnapshot(sources, total, len(rows) > limit, observed)

    def _read_source(self, row, principal, authority_scope):
        turn = None if row["turn_id"] is None else self._turns.get(row["turn_id"])
        job = None if row["job_id"] is None else self._runtime.get_job(row["job_id"])
        if (
            row["turn_id"] is not None
            and turn is None
            or (row["job_id"] is not None and job is None)
        ):
            raise ValueError("Work owner evidence is missing.")
        run_id = None if turn is None else turn.run_id
        if turn is not None:
            if self._conversations.get_private_session(turn.conversation_id, principal) is None:
                raise ValueError("Work conversation authority is unavailable.")
            if turn.execution_profile not in {
                AGENT_SESSION_EXECUTION_PROFILE,
                AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
                AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
                AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
                FUNCTION_TOOLS_PROFILE,
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }:
                raise ValueError("Native work owner profile is unavailable.")
            if turn.job_id is None and job is not None:
                run_id = self._read_early_run(turn, job, authority_scope)
            elif turn.job_id != row["job_id"]:
                raise ValueError("Work owner linkage changed.")
            if turn.run_id is not None:
                run = self._runtime.get_run(turn.run_id)
                if job is None or run is None or run.job_id != job.id:
                    raise ValueError("Work Run linkage is inconsistent.")
            if turn.move_id is not None:
                move = self._runtime.get_move(turn.move_id)
                if move is None or turn.run_id is None or move.run_id != turn.run_id:
                    raise ValueError("Work Move linkage is inconsistent.")
        relevance = memory = None
        if job is not None and job.job_type == RELEVANCE_HOST_PROJECTION_JOB_TYPE:
            relevance = self._relevance_projections.get(job.id)
            if relevance is None or turn is not None:
                raise ValueError("Index work owner evidence is missing or inconsistent.")
        if job is not None and job.job_type == MEMORY_REVECTORIZE_JOB_TYPE:
            memory = self._memory_authorizations.get(job.id)
            if memory is None or turn is not None:
                raise ValueError("Memory work owner evidence is missing or inconsistent.")
        return BackgroundWorkSource(
            row["item_key"], row["created_at"], turn, job, relevance, memory, run_id
        )

    def _read_early_run(self, turn, job, authority_scope):
        """Validate the command owner's exact pre-settlement link on this snapshot."""
        metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
        dispatch = self._idempotency.get(
            scope=CommandIdempotencyScope(
                command_name="kernel.agent_runs.invoke",
                command_origin="local.http",
                authority_scope=authority_scope,
                profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            ),
            idempotency_key=f"conversation-turn-{turn.turn_id}",
        )
        delegation = self._delegations.get(metadata["delegation_id"])
        if (
            dispatch is None
            or dispatch.invocation_id != metadata["invocation_id"]
            or job.job_type != "agent.run.v1"
            or (turn.command_origin != "local.http")
            or (turn.claimed_generation_id is None)
            or (turn.execution_profile != metadata["execution_profile"])
            or (delegation is None)
            or (delegation.delegation_scope_digest != metadata["delegation_scope_digest"])
            or any(
                (
                    delegation.scope.payload[key] != value
                    for key, value in {
                        "job_id": job.id,
                        "invocation_id": metadata["invocation_id"],
                        "authority_scope": authority_scope,
                        "command_origin": turn.command_origin,
                        "agent_binding_digest": metadata["binding_digest"],
                        "plan_commitment": metadata["plan_commitment"],
                    }.items()
                )
            )
            or (metadata["initiator"]["command_origin"] != turn.command_origin)
        ):
            raise ValueError("Early Agent work linkage is unavailable.")
        for field in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            if metadata["binding"][field] != getattr(turn.selection, field):
                raise ValueError("Early Agent work selection is inconsistent.")
        run = self._runtime.get_run(delegation.scope.payload["run_id"])
        if (
            run is None
            or run.job_id != job.id
            or (turn.run_id is not None and turn.run_id != run.id)
        ):
            raise ValueError("Early Agent work Run is inconsistent.")
        return run.id
