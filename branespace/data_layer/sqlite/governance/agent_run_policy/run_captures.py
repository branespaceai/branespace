"""Read one immutable Run budget from its canonical Job creation metadata."""

import json
from contextlib import nullcontext

from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
    AgentRunPolicySnapshot,
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyCaptureError


def read_captured_agent_run_policy(connection, *, run_id, require_capture=False, transactions=None):
    """Join canonical Job/Run roots and their projections in one read snapshot.

    Current policy is deliberately not consulted: history and settlement retain
    the captured value even when the current operator policy has changed.
    """
    if type(run_id) is not str or not run_id or type(require_capture) is not bool:
        raise AgentRunPolicyCaptureError("agent_run_policy_capture_invalid")
    with nullcontext() if connection.in_transaction else sqlite_read_snapshot(connection):
        runtime = SQLiteRuntimeStore(connection)
        run = runtime.get_run(run_id)
        job = None if run is None else runtime.get_job(run.job_id)
        if run is None or job is None or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_missing")
        events = SQLiteEventStore(connection, transactions=transactions)
        run_event = _creation_event(connection, events, RUN_CREATED_EVENT_TYPE, "run_id", run.id)
        job_event = _creation_event(connection, events, JOB_CREATED_EVENT_TYPE, "job_id", job.id)
        if (
            _encoded(run_event.payload)
            != _encoded({"run_id": run.id, "job_id": job.id, "state": "queued"})
            or _encoded(job_event.payload)
            != _encoded(
                {
                    "job_id": job.id,
                    "job_type": job.job_type,
                    "state": "queued",
                    "payload": job.payload,
                }
            )
            or job_event.sequence >= run_event.sequence
        ):
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_inconsistent")
        metadata = validate_recorded_sequential_agent_run_job_metadata(job_event.payload["payload"])
        if "agent_run_policy" in metadata:
            return agent_run_policy_snapshot_from_value(metadata["agent_run_policy"])
        if require_capture:
            raise AgentRunPolicyCaptureError("agent_run_policy_capture_missing")
        return AgentRunPolicySnapshot(None, AgentRunPolicy(HISTORICAL_MAXIMUM_MODEL_ROUNDS))


def _encoded(value):
    # JSON truth and numeric 1 must not compare equal as Python mapping values.
    return json.dumps(to_json_compatible(value), sort_keys=True, allow_nan=False)


def _creation_event(connection, events, event_type, field, identity):
    # Literal paths let SQLite use the existing event-identity expression indexes.
    path = {"job_id": "'$.job_id'", "run_id": "'$.run_id'"}[field]
    rows = connection.execute(
        "SELECT id FROM events WHERE event_type = ? "
        f"AND json_extract(payload_json, {path}) = ? ORDER BY sequence LIMIT 2",
        (event_type, identity),
    ).fetchall()
    if len(rows) != 1:
        raise AgentRunPolicyCaptureError("agent_run_policy_parent_not_unique")
    event = events.get_event(rows[0]["id"])
    if event is None or event.source != RUNTIME_EVENT_SOURCE:
        raise AgentRunPolicyCaptureError("agent_run_policy_parent_source_invalid")
    return event
