"""One bounded read of a Run's captured policy and its canonical roots."""

import json
from importlib import import_module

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

from .events import _correlation
from .read import _rows

_FIELDS = {
    "run": ("id", "job_id", "state", "created_at", "updated_at"),
    "job": ("id", "job_type", "state", "payload_json", "created_at", "updated_at"),
    "event": ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at"),
}


def _query(run_id, dialect):
    bind = (
        (lambda key: ":" + key)
        if dialect in ("sqlite", "oracle")
        else (lambda key: "%(" + key + ")s")
    )
    ctes = ["captured_run AS (SELECT * FROM runs WHERE id=" + bind("run_id") + ")"]
    for role, field in (("run", "id"), ("job", "job_id")):
        identity = "captured_run." + field
        if dialect == "postgresql":
            # A scalar root keeps the bounded event lookup parameterized, so
            # ORDER BY/LIMIT cannot turn it into a scan of all creation events.
            identity = "(SELECT " + field + " FROM captured_run)"
        if dialect == "sqlite":
            # Drop the column's TEXT affinity, not its value. JSON extraction
            # indexes have no affinity; coercing them would prevent an index seek.
            identity = "+" + identity
        # Both roots are UUID-width native identities. Supply the caller's
        # bound key so Oracle can choose its typed sparse candidate index.
        correlation = _correlation(role + "_id", identity, dialect, run_id)
        source = (
            "events WHERE " + correlation + " AND "
            if dialect == "postgresql"
            else "captured_run JOIN events ON " + correlation + " WHERE "
        )
        selected = "SELECT sequence FROM " + source + "event_type=" + bind(role + "_type")
        selected += " ORDER BY sequence"
        if dialect == "sqlserver":
            selected = selected.replace("SELECT ", "SELECT TOP (2) ", 1)
        elif dialect == "oracle":
            selected += " FETCH FIRST 2 ROWS ONLY"
        else:
            selected += " LIMIT 2"
        ctes.append("captured_" + role + "_events AS (" + selected + ")")
    # Union only the two bounded key sets. In particular, Oracle CLOB payloads
    # are neither unioned nor cast/truncated. No Cartesian product of events.
    ctes.append(
        "captured_events AS (SELECT 'run' AS event_role,sequence FROM captured_run_events "
        "UNION ALL SELECT 'job' AS event_role,sequence FROM captured_job_events)"
    )
    fields = [
        f"{alias}.{field} AS {role}_{field}"
        for role, alias in (("run", "r"), ("job", "j"), ("event", "e"))
        for field in _FIELDS[role]
    ]
    sql = (
        "WITH "
        + ",".join(ctes)
        + " SELECT k.event_role,"
        + ",".join(fields)
        + " FROM captured_run r LEFT JOIN jobs j ON j.id=r.job_id "
        "LEFT JOIN captured_events k ON 1=1 LEFT JOIN events e ON e.sequence=k.sequence "
        "ORDER BY k.event_role,e.sequence"
    )
    return sql, {
        "run_id": run_id,
        "run_type": RUN_CREATED_EVENT_TYPE,
        "job_type": JOB_CREATED_EVENT_TYPE,
    }


def _decoders(dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.extensions.runtime.store import job_from_row, run_from_row
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row

        return run_from_row, job_from_row, event_from_row
    runtime = import_module(f"branespace.data_layer.{dialect}.extensions.runtime")
    events = import_module(f"branespace.data_layer.{dialect}.substrate.events")
    return runtime._run, runtime._job, events._event


def _value(row, role):
    return {field: row[f"{role}_{field}"] for field in _FIELDS[role]}


def _encoded(value):
    # Python mapping equality would conflate JSON true and numeric 1.
    return json.dumps(to_json_compatible(value), sort_keys=True, allow_nan=False)


def read_captured_policy(connection, *, run_id, require_capture, dialect):
    """Keep the caller's snapshot/writer; every call observes preceding writes."""
    if type(run_id) is not str or not run_id or type(require_capture) is not bool:
        raise AgentRunPolicyCaptureError("agent_run_policy_capture_invalid")
    sql, parameters = _query(run_id, dialect)
    rows = _rows(connection, sql, parameters, dialect)
    if not rows or rows[0]["job_id"] is None:
        raise AgentRunPolicyCaptureError("agent_run_policy_parent_missing")
    decode_run, decode_job, decode_event = _decoders(dialect)
    run, job = decode_run(_value(rows[0], "run")), decode_job(_value(rows[0], "job"))
    return captured_policy_from_roots(
        job,
        run,
        tuple(
            (row["event_role"], _value(row, "event"))
            for row in rows
            if row["event_role"] is not None
        ),
        require_capture=require_capture,
        decode_event=decode_event,
    )


def captured_policy_from_roots(job, run, roots, *, require_capture, decode_event):
    """Validate already acquired roots against the same cut's parent records."""
    if job is None or run is None:
        raise AgentRunPolicyCaptureError("agent_run_policy_parent_missing")
    if run.job_id != job.id or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
        raise AgentRunPolicyCaptureError("agent_run_policy_parent_missing")
    grouped = {"run": [], "job": []}
    for role, row in roots:
        if role not in grouped:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_inconsistent")
        grouped[role].append(row)
    events = {}
    for role in ("run", "job"):
        if len(grouped[role]) != 1:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_not_unique")
        event = decode_event(grouped[role][0])
        if event.source != RUNTIME_EVENT_SOURCE:
            raise AgentRunPolicyCaptureError("agent_run_policy_parent_source_invalid")
        events[role] = event
    run_event, job_event = events["run"], events["job"]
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
