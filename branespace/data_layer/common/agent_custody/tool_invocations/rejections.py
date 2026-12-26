"""Read a proposal rejection ledger and its owning Run in one bounded statement."""

from functools import lru_cache
from sys import modules

from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS, _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.graph_sets.selections import _EVENT
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_PROPOSAL_REJECTED_EVENT,
    validate_tool_proposal_rejection_fact,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_PROPOSALS
from branespace.kernel.ports.tools.rejections import ToolProposalRejectionPersistenceError


def rejection_root(job, run):
    if run is None or job is None or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE:
        raise ToolProposalRejectionPersistenceError("tool_rejection_root_invalid")
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if metadata["execution_profile"] not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
        raise ToolProposalRejectionPersistenceError("tool_rejection_profile_invalid")
    return job, run, metadata


def rejection_predecessor(store, value, expected_job_id, expected_binding_digest):
    job, run, metadata = store._root(value["run_id"])
    metadata = validate_sequential_agent_run_job_metadata(job.payload)
    prior = store._read(run.id)
    moves = store._runtime.list_moves_for_run(run.id)
    if (
        job.id != expected_job_id
        or metadata["binding_digest"] != expected_binding_digest
        or job.state is not JobState.RUNNING
        or run.state is not RunState.RUNNING
        or not moves
        or moves[-1].id != value["source_model_move_id"]
        or any(move.state is not MoveState.COMPLETED for move in moves)
        or any(move.sequence != ordinal for ordinal, move in enumerate(moves, 1))
        or any(
            event.payload["source_model_move_id"] == value["source_model_move_id"]
            for event in prior
        )
        or (prior and prior[-1].payload["proposal_ordinal"] >= value["proposal_ordinal"])
        or len(prior) >= MAX_PROPOSALS
    ):
        raise ToolProposalRejectionPersistenceError("tool_rejection_parent_invalid")
    store._require_source(value, metadata)
    return run, metadata, prior


def append_rejection_event(store, value, run, metadata, prior):
    event = store._events.append(
        event_type=TOOL_PROPOSAL_REJECTED_EVENT,
        actor_id=metadata["agent_provider_plugin_id"],
        source=TOOL_INVOCATION_EVENT_SOURCE,
        payload=value,
    )
    if store._read(run.id) != prior + (event,):
        raise ToolProposalRejectionPersistenceError("tool_rejection_readback_invalid")
    return event


def rejection_source(store, value, metadata):
    move = store._runtime.get_move(value["source_model_move_id"])
    selected = {
        SavedToolBinding(item).digest for item in metadata["binding"]["function_tool_bindings"]
    }
    if (
        move is None
        or move.run_id != value["run_id"]
        or move.state is not MoveState.COMPLETED
        or move.move_type != "agent.run.model_inference.v1"
        or move.payload.get("binding_digest") != metadata["binding_digest"]
        or move.payload.get("execution_profile") != metadata["execution_profile"]
        or (value["binding_digest"] is not None and value["binding_digest"] not in selected)
    ):
        raise ToolProposalRejectionPersistenceError("tool_rejection_source_invalid")
    return move


def checked_rejection_sequence(store, value, move, rows):
    if len(rows) > 1:
        raise ToolProposalRejectionPersistenceError("tool_rejection_approval_invalid")
    for row in rows:
        approval = store._approvals.get_by_id(row["approval_id"])
        if (
            approval is None
            or approval.payload["run_id"] != value["run_id"]
            or approval.payload["source_model_move_id"] != move.id
            or approval.payload["state"] not in {"denied", "expired", "invalidated"}
        ):
            raise ToolProposalRejectionPersistenceError("tool_rejection_approval_not_terminal")
    return move.sequence


@lru_cache(maxsize=5)
def _query(dialect):
    native = _Native(dialect)
    run_id = native.bind("run_id")
    # Keep the original event-type/Run index and the extra rejection that
    # distinguishes a full ledger from an overflowing one.
    limit = MAX_PROPOSALS + 1
    match = native.match("run_id", value=run_id)
    if dialect == "postgresql":
        # The expression index uses the database collation. Keep the original
        # index lookup as well as the byte-exact, typed comparison.
        match = f"(e.payload_json::jsonb ->> 'run_id') = {run_id} AND " + match
    candidates = (
        "SELECT "
        + (f"TOP ({limit}) " if dialect == "sqlserver" else "")
        + "e.* FROM "
        + native.table("events")
        + " e WHERE e.event_type="
        + native.bind("kind")
        + " AND ("
        + match
        + ") ORDER BY e.sequence"
    )
    if dialect != "sqlserver":
        candidates += (
            f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}"
        )
    fields = [
        f"{alias}.{key} AS {owner}_{key}"
        for owner, alias, names in (
            ("job", "j", _FIELDS["job"]),
            ("run", "r", _FIELDS["run"]),
            ("event", "e", _EVENT),
        )
        for key in names
    ]
    return (
        "WITH rejected AS ("
        + candidates
        + ") SELECT "
        + ",".join(fields)
        + " FROM "
        + native.table("runs")
        + " r LEFT JOIN "
        + native.table("jobs")
        + " j ON j.id=r.job_id LEFT JOIN rejected e ON 1=1 WHERE r.id="
        + run_id
        + " ORDER BY e.sequence"
    )


def read_rejection_ledger(store, run_id, *, dialect, readers):
    if not native_readers_match((store, store._runtime, store._events), readers, store._connection):
        return NotImplemented
    rows = _read(
        store._connection,
        _query(dialect),
        {"kind": TOOL_PROPOSAL_REJECTED_EVENT, "run_id": run_id},
        dialect=dialect,
        bound=MAX_PROPOSALS + 1,
    )
    if not rows:
        raise ToolProposalRejectionPersistenceError("tool_rejection_root_invalid")

    def fields(row, owner, names):
        return {key: row[f"{owner}_{key}"] for key in names}

    runtime = modules[readers[1][0].__module__]
    run = getattr(runtime, "run_from_row" if dialect == "sqlite" else "_run")(
        fields(rows[0], "run", _FIELDS["run"])
    )
    job = (
        None
        if rows[0]["job_id"] is None
        else getattr(runtime, "job_from_row" if dialect == "sqlite" else "_job")(
            fields(rows[0], "job", _FIELDS["job"])
        )
    )
    _, _, metadata = rejection_root(job, run)
    if len(rows) > MAX_PROPOSALS:
        raise ToolProposalRejectionPersistenceError("tool_rejection_limit_invalid")
    decode = event_decoder(dialect)
    events = (decode(fields(row, "event", _EVENT)) for row in rows if row["event_id"] is not None)
    return replay_rejections(store, run_id, metadata, events)


def replay_rejections(store, run_id, metadata, events):
    result, sources = [], set()
    ordinal = source_sequence = 0
    for event in events:
        if event is None:
            raise ToolProposalRejectionPersistenceError("tool_rejection_event_missing")
        value = validate_tool_proposal_rejection_fact(event.payload)
        if (
            event.event_type != TOOL_PROPOSAL_REJECTED_EVENT
            or event.source != TOOL_INVOCATION_EVENT_SOURCE
            or event.actor_id != metadata["agent_provider_plugin_id"]
            or value["run_id"] != run_id
            or value["proposal_ordinal"] <= ordinal
            or value["source_model_move_id"] in sources
        ):
            raise ToolProposalRejectionPersistenceError("tool_rejection_lineage_invalid")
        sequence = store._require_source(value, metadata)
        if sequence <= source_sequence:
            raise ToolProposalRejectionPersistenceError("tool_rejection_source_order_invalid")
        sources.add(value["source_model_move_id"])
        ordinal, source_sequence = value["proposal_ordinal"], sequence
        result.append(event)
    return tuple(result)
