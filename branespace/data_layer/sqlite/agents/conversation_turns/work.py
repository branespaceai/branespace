"""Read-only early Run linkage owned by the durable conversation adapter.

Legacy sequential turns publish their explicit Job link only at settlement.
The command owner already reserves the exact invocation before dispatch under
its closed namespace and deterministic turn key. This projection uses those
facts, never temporal proximity, to cover the intervening interval.
"""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.agents.delegations.store import SQLiteSequentialRunDelegationStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnRecord
from branespace.kernel.domain.extensions.runtime import Job
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope

# Scope predicates mirror the existing sequential start owner. The bounded page
# rereads and validates every selected candidate with the owner parsers below.
AGENT_WORK_LINK_CTES = """
early_turn_jobs AS (
    SELECT t.turn_id, j.id AS job_id
    FROM conversation_agent_turns t
    JOIN command_idempotency i ON t.turn_id = substr(i.idempotency_key, 19)
        AND i.idempotency_key = 'conversation-turn-' || t.turn_id
    JOIN agent_run_sequential_delegations d ON d.invocation_id = i.invocation_id
    JOIN jobs j ON j.id = d.job_id AND j.job_type = 'agent.run.v1'
    WHERE t.job_id IS NULL AND t.state != 'queued'
      AND (t.state IN ('running', 'cancellation_requested') OR j.state IN ('queued', 'running'))
      AND i.command_name = 'kernel.agent_runs.invoke'
      AND i.command_origin = 'local.http' AND t.command_origin = 'local.http'
      AND i.authority_scope = :authority_scope
      AND i.profile_namespace = 'agent.run.sequential.trusted_host.v1'
      AND i.caller_plugin_id = '' AND i.capability_name = '' AND i.requested_provider_id = ''
      AND i.invocation_id != ''
), turn_work_links AS (
    SELECT turn_id, job_id FROM conversation_agent_turns
      WHERE job_id IS NOT NULL AND state IN ('queued', 'running', 'cancellation_requested')
    UNION
    SELECT t.turn_id, t.job_id FROM active_jobs j
      JOIN conversation_agent_turns t ON t.job_id = j.id
    UNION ALL SELECT turn_id, job_id FROM early_turn_jobs
)
"""


def read_early_sequential_turn_run(
    connection: sqlite3.Connection,
    *,
    turn: AgentSessionTurnRecord,
    job: Job,
    authority_scope: str,
) -> str:
    """Return the exact Run id, or reject incomplete/conflicting owner evidence."""
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    dispatch = SQLiteCommandIdempotencyRegistry(connection).get(
        scope=CommandIdempotencyScope(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            authority_scope=authority_scope,
            profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        ),
        idempotency_key=f"conversation-turn-{turn.turn_id}",
    )
    delegation = SQLiteSequentialRunDelegationStore(connection).get(metadata["delegation_id"])
    if (
        dispatch is None
        or dispatch.invocation_id != metadata["invocation_id"]
        or job.job_type != "agent.run.v1"
        or turn.command_origin != "local.http"
        or turn.claimed_generation_id is None
        or turn.execution_profile != metadata["execution_profile"]
        or delegation is None
        or delegation.scope.payload["job_id"] != job.id
        or delegation.scope.payload["invocation_id"] != metadata["invocation_id"]
        or delegation.delegation_scope_digest != metadata["delegation_scope_digest"]
        or delegation.scope.payload["authority_scope"] != authority_scope
        or delegation.scope.payload["command_origin"] != turn.command_origin
        or delegation.scope.payload["agent_binding_digest"] != metadata["binding_digest"]
        or delegation.scope.payload["plan_commitment"] != metadata["plan_commitment"]
        or metadata["initiator"]["command_origin"] != turn.command_origin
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
    run = SQLiteRuntimeStore(connection).get_run(delegation.scope.payload["run_id"])
    if run is None or run.job_id != job.id or (turn.run_id is not None and turn.run_id != run.id):
        raise ValueError("Early Agent work Run is inconsistent.")
    return run.id
