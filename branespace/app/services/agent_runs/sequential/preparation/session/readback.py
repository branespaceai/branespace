"""Strict fresh SQLite readback for initialized sequential agent sessions."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sessions.session_turns import AGENT_SESSION_TURN_EVENT_SOURCE
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    Job,
    JobState,
    Run,
    RunState,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)


def _strict_session_initialization_readback(
    *,
    app_home: Path,
    expected_job: Job,
    expected_run: Run,
    expected_delegation: SequentialRunDelegation,
    initiator: AgentRunInitiator,
    agent_provider_plugin_id: str,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    require_turn_binding: bool = False,
) -> tuple[Job, Run, SequentialRunDelegation]:
    with (
        closing(connect_readonly_database(database_path(app_home))) as connection,
        sqlite_read_snapshot(connection),
    ):
        runtime = SQLiteRuntimeStore(connection)
        delegation_store = SQLiteSequentialRunDelegationStore(connection)
        job = runtime.get_job(expected_job.id)
        run = runtime.get_run(expected_run.id)
        delegation = delegation_store.get(expected_delegation.delegation_id)
        move_prefix = delegation_store.get_move_prefix(expected_run.id)
        matching_events = SQLiteEventStore(connection).list_events_for_job_or_run(
            job_id=expected_job.id, run_id=expected_run.id
        )
    if (
        job != expected_job
        or run != expected_run
        or delegation != expected_delegation
        or job is None
        or run is None
        or delegation is None
        or job.state is not JobState.RUNNING
        or run.state is not RunState.RUNNING
        or run.job_id != job.id
        or move_prefix is None
        or move_prefix.delegation_id != expected_delegation.delegation_id
        or move_prefix.run_id != expected_run.id
        or move_prefix.move_count != 0
        or move_prefix.last_move_id is not None
        or move_prefix.last_move_state is not None
        or delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
        or job.payload["delegation_id"] != delegation.delegation_id
        or job.payload["delegation_scope_digest"] != delegation.delegation_scope_digest
        or job.payload["binding"] != binding.payload
        or job.payload["binding_digest"] != binding.digest
        or job.payload["authority_scope_schema_id"] != authority_scope.payload["schema_id"]
        or job.payload["authority_scope_digest"] != authority_scope.digest
        or authority_scope.payload["binding_digest"] != binding.digest
        or authority_scope.payload["plan_commitment"] != delegation.scope.payload["plan_commitment"]
    ):
        raise RuntimeError("sequential session initialization readback is incoherent.")
    if require_turn_binding:
        if (
            not matching_events
            or matching_events[-1].event_type != FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            or matching_events[-1].source != AGENT_SESSION_TURN_EVENT_SOURCE
            or matching_events[-1].actor_id != initiator.actor_id
        ):
            raise RuntimeError("sequential session initialization turn binding is missing.")
        # The caller follows this Root readback with strict consumed-challenge
        # and canonical turn readback before returning any launch custody.
        matching_events = matching_events[:-1]
    if tuple(event.event_type for event in matching_events) != (
        JOB_CREATED_EVENT_TYPE,
        JOB_STATE_CHANGED_EVENT_TYPE,
        RUN_CREATED_EVENT_TYPE,
        RUN_STATE_CHANGED_EVENT_TYPE,
    ) or tuple(event.actor_id for event in matching_events) != (
        initiator.actor_id,
        initiator.actor_id,
        agent_provider_plugin_id,
        agent_provider_plugin_id,
    ):
        raise RuntimeError("sequential session initialization events are incoherent.")
    return job, run, delegation
