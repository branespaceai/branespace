"""Bounded, metadata-only inspection for ADR-123 sequential agent Runs.

The reader protocol is intentionally read-only and snapshot-shaped.  A SQLite
adapter must obtain one coherent snapshot and may summarize the full Move
prefix with count queries while materializing only the requested page.  This
service never receives a provider, worker launcher, observer, or mutation
port, so a fresh process cannot accidentally resume work.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.computer_scope_integrity import (
    job_metadata_matches_immutable_delegation_scope,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialMoveFactEvidence as SequentialMoveInspectionEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_CANCELLATION_REASONS,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_REASONS,
    SEQUENTIAL_RUNTIME_EVENT_SOURCE,
    SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_move_metadata_payload,
    validate_agent_run_sequential_terminal_closure_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_inspection_contracts import (
    AgentRunSequentialInspection,
    AgentRunSequentialMoveInspectionItem,
    AgentRunSequentialMovePage,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event

SEQUENTIAL_INSPECTION_SCHEMA_ID = "agent.run.sequential.inspection.v1"
SEQUENTIAL_MOVE_PAGE_SCHEMA_ID = "agent.run.sequential.move_page.v1"
SEQUENTIAL_MOVE_ITEM_SCHEMA_ID = "agent.run.sequential.move_inspection_item.v1"
SEQUENTIAL_INSPECTION_DEFAULT_PAGE_LIMIT = 256
SEQUENTIAL_INSPECTION_MAX_PAGE_LIMIT = 256
_SIGNED_64_MAX = (1 << 63) - 1


class SequentialInspectionUnavailable(RuntimeError):
    """The bounded coherent read could not be completed."""


class SequentialInspectionStructuralInvalid(RuntimeError):
    """The coherent read found contradictory durable lifecycle rows."""


@dataclass(frozen=True, slots=True)
class SequentialMovePrefixSummary:
    """Count-only full-prefix proof plus one bounded page."""

    observed_total: int
    completed_prefix_count: int
    failed_tail: SequentialMoveInspectionEvidence | None
    active_move: SequentialMoveInspectionEvidence | None
    items: tuple[SequentialMoveInspectionEvidence, ...]
    next_after_sequence: int | None
    structurally_valid: bool = True


@dataclass(frozen=True, slots=True)
class SequentialInspectionSnapshot:
    job: Job
    run: Run
    delegation: SequentialRunDelegation
    moves: SequentialMovePrefixSummary
    success_trace: Event | None
    terminal_closure: Event | None
    success_trace_count: int
    terminal_closure_count: int
    worker_custody_state: str
    observation_lane_state: str
    observation_fact_count: int
    resource_quarantined: bool
    pending_computer_approval_id: str | None = None
    pending_computer_approval_state: str | None = None
    computer_effect_outcome_unknown: bool = False
    role_effect_outcome_unknown: bool = False
    commit_or_readback_unknown: bool = False


class SequentialInspectionSnapshotReader(Protocol):
    """One coherent, bounded, read-only snapshot operation."""

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot | None: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentRunInspection:
    classification: str
    reason_code: str | None
    record: Mapping[str, Any] | None

    def __post_init__(self) -> None:
        payload = AgentRunSequentialInspection(
            {
                "schema_id": SEQUENTIAL_INSPECTION_SCHEMA_ID,
                "schema_version": 1,
                "classification": self.classification,
                "reason_code": self.reason_code,
                "record": self.record,
            }
        ).payload
        object.__setattr__(self, "classification", payload["classification"])
        object.__setattr__(self, "reason_code", payload["reason_code"])
        object.__setattr__(self, "record", payload["record"])

    def to_payload(self) -> Mapping[str, Any]:
        return AgentRunSequentialInspection(
            {
                "schema_id": SEQUENTIAL_INSPECTION_SCHEMA_ID,
                "schema_version": 1,
                "classification": self.classification,
                "reason_code": self.reason_code,
                "record": self.record,
            }
        ).payload


class SequentialAgentRunInspector:
    def __init__(self, reader: SequentialInspectionSnapshotReader) -> None:
        method = getattr(reader, "read_sequential_inspection_snapshot", None)
        if not callable(method):
            raise TypeError("sequential inspection reader is incomplete.")
        self._reader = reader

    def inspect(
        self,
        *,
        job_id: str,
        after_sequence: int = 0,
        page_limit: int = SEQUENTIAL_INSPECTION_DEFAULT_PAGE_LIMIT,
    ) -> SequentialAgentRunInspection:
        _require_uuid(job_id)
        if type(after_sequence) is not int or after_sequence < 0 or after_sequence > _SIGNED_64_MAX:
            raise ValueError("after_sequence must be a nonnegative signed-64-bit integer.")
        if (
            type(page_limit) is not int
            or page_limit < 1
            or page_limit > SEQUENTIAL_INSPECTION_MAX_PAGE_LIMIT
        ):
            raise ValueError("page_limit must be between 1 and 256.")
        try:
            snapshot = self._reader.read_sequential_inspection_snapshot(
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
        except SequentialInspectionStructuralInvalid:
            return _invalid()
        except SequentialInspectionUnavailable:
            return _unavailable()
        except Exception:
            return _unavailable()
        return classify_sequential_inspection_snapshot(
            snapshot,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )


def classify_sequential_inspection_snapshot(snapshot, *, job_id, after_sequence, page_limit):
    """Pure classification shared by inspection reads and the publication writer."""
    if snapshot is None:
        return _unavailable()
    try:
        return _classify_snapshot(
            snapshot,
            requested_job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
    except Exception:
        return _invalid()


class _InspectionInvalid(RuntimeError):
    pass


def _classify_snapshot(
    snapshot: SequentialInspectionSnapshot,
    *,
    requested_job_id: str,
    after_sequence: int,
    page_limit: int,
) -> SequentialAgentRunInspection:
    if type(snapshot) is not SequentialInspectionSnapshot:
        raise _InspectionInvalid
    job, run, delegation = snapshot.job, snapshot.run, snapshot.delegation
    if (
        type(job) is not Job
        or type(run) is not Run
        or type(delegation) is not SequentialRunDelegation
        or job.id != requested_job_id
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        or run.job_id != job.id
        or delegation.scope.job_id != job.id
        or delegation.scope.run_id != run.id
    ):
        raise _InspectionInvalid
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if (
        metadata["delegation_id"] != delegation.delegation_id
        or metadata["delegation_scope_digest"] != delegation.delegation_scope_digest
        or metadata["invocation_id"] != delegation.scope.invocation_id
        or metadata["execution_profile"] != delegation.scope.payload["execution_profile"]
        or not job_metadata_matches_immutable_delegation_scope(
            metadata=metadata,
            delegation=delegation,
        )
    ):
        raise _InspectionInvalid
    _require_computer_metadata_shape(snapshot)
    page, active = _validate_move_summary(
        snapshot.moves,
        job=job,
        run=run,
        metadata=metadata,
        after_sequence=after_sequence,
        page_limit=page_limit,
    )
    observation = _validate_observation(snapshot, metadata=metadata)
    if (
        type(snapshot.success_trace_count) is not int
        or type(snapshot.terminal_closure_count) is not int
        or snapshot.success_trace_count != int(snapshot.success_trace is not None)
        or snapshot.terminal_closure_count != int(snapshot.terminal_closure is not None)
    ):
        raise _InspectionInvalid
    success = _validate_success_trace(snapshot.success_trace, metadata=metadata)
    closure = _validate_closure(
        snapshot.terminal_closure,
        metadata=metadata,
        job=job,
        run=run,
        delegation=delegation,
        moves=snapshot.moves,
    )
    classification, reason = _classification(
        snapshot,
        success=success,
        closure=closure,
        active=active,
    )
    if classification in {"invalid", "unavailable"}:
        raise _InspectionInvalid
    worker_state = (
        "terminated_proven"
        if classification in {"completed", "failed", "cancelled"}
        else snapshot.worker_custody_state
    )
    record = {
        "invocation_id": metadata["invocation_id"],
        "job_id": job.id,
        "run_id": run.id,
        "execution_profile": metadata["execution_profile"],
        "memory_mode": metadata["binding"]["memory_mode"],
        "job_state": job.state.value,
        "run_state": run.state.value,
        "binding_digest": metadata["binding_digest"],
        "authority_scope_digest": metadata["authority_scope_digest"],
        "delegation_id": delegation.delegation_id,
        "delegation_scope_digest": delegation.delegation_scope_digest,
        "delegation_state": delegation.state.value,
        "delegation_revision": delegation.revision,
        "delegation_terminal_reason": (
            None if delegation.terminal_reason is None else delegation.terminal_reason.value
        ),
        "worker_custody_state": worker_state,
        "agent_worker_trust_class": "trusted_local_plugin",
        "plugin_code_containment": "none",
        "move_count": snapshot.moves.observed_total,
        "active_move_id": None if active is None else active.move.id,
        "active_move_sequence": None if active is None else active.move.sequence,
        "pending_computer_approval_id": snapshot.pending_computer_approval_id,
        "pending_computer_approval_state": snapshot.pending_computer_approval_state,
        "success_trace_event_id": None if success is None else success.id,
        "terminal_closure_event_id": None if closure is None else closure.id,
        "observation_lane_state": observation,
        "resource_quarantined": snapshot.resource_quarantined,
        "move_page": page,
    }
    return SequentialAgentRunInspection(
        classification=classification,
        reason_code=reason,
        record=record,
    )


def _require_computer_metadata_shape(snapshot: SequentialInspectionSnapshot) -> None:
    pending = snapshot.pending_computer_approval_id is not None
    if (
        pending != (snapshot.pending_computer_approval_state is not None)
        or snapshot.pending_computer_approval_state not in {None, "prepared", "approved"}
        or type(snapshot.computer_effect_outcome_unknown) is not bool
        or type(snapshot.role_effect_outcome_unknown) is not bool
        or type(snapshot.commit_or_readback_unknown) is not bool
        or type(snapshot.resource_quarantined) is not bool
        or (
            pending
            and (
                snapshot.worker_custody_state != "active_current"
                or snapshot.job.state is not JobState.RUNNING
                or snapshot.run.state is not RunState.RUNNING
                or snapshot.delegation.state is not SequentialRunDelegationState.ACTIVE
                or snapshot.moves.active_move is not None
                or snapshot.computer_effect_outcome_unknown
                or snapshot.role_effect_outcome_unknown
                or snapshot.commit_or_readback_unknown
            )
        )
    ):
        raise _InspectionInvalid


def _validate_move_summary(
    summary: SequentialMovePrefixSummary,
    *,
    job: Job,
    run: Run,
    metadata: Mapping[str, Any],
    after_sequence: int,
    page_limit: int,
) -> tuple[Mapping[str, Any], SequentialMoveInspectionEvidence | None]:
    if (
        type(summary) is not SequentialMovePrefixSummary
        or not summary.structurally_valid
        or type(summary.observed_total) is not int
        or not 0 <= summary.observed_total <= _SIGNED_64_MAX
        or type(summary.completed_prefix_count) is not int
        or not 0 <= summary.completed_prefix_count <= summary.observed_total
        or len(summary.items) > page_limit
        or (summary.failed_tail is not None and summary.active_move is not None)
    ):
        raise _InspectionInvalid
    tail_count = int(summary.failed_tail is not None or summary.active_move is not None)
    if summary.completed_prefix_count + tail_count != summary.observed_total:
        raise _InspectionInvalid
    page_stop = min(summary.observed_total, after_sequence + page_limit)
    expected_sequences = tuple(range(after_sequence + 1, page_stop + 1))
    if tuple(item.move.sequence for item in summary.items) != expected_sequences:
        raise _InspectionInvalid
    expected_next = (
        summary.items[-1].move.sequence
        if summary.items and summary.items[-1].move.sequence < summary.observed_total
        else None
    )
    if summary.next_after_sequence != expected_next:
        raise _InspectionInvalid
    page_items = tuple(
        _move_item(item, job=job, run=run, metadata=metadata, is_tail=_is_tail(summary, item))
        for item in summary.items
    )
    for tail in (summary.failed_tail, summary.active_move):
        if tail is not None:
            _move_item(tail, job=job, run=run, metadata=metadata, is_tail=True)
            if tail.move.sequence != summary.observed_total:
                raise _InspectionInvalid
    return (
        AgentRunSequentialMovePage(
            {
                "schema_id": SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
                "schema_version": 1,
                "job_id": job.id,
                "run_id": run.id,
                "after_sequence": after_sequence,
                "page_limit": page_limit,
                "observed_total": summary.observed_total,
                "items": list(page_items),
                "next_after_sequence": summary.next_after_sequence,
            }
        ).payload,
        summary.active_move,
    )


def _is_tail(
    summary: SequentialMovePrefixSummary,
    item: SequentialMoveInspectionEvidence,
) -> bool:
    return item == summary.failed_tail or item == summary.active_move


def _move_item(
    evidence: SequentialMoveInspectionEvidence,
    *,
    job: Job,
    run: Run,
    metadata: Mapping[str, Any],
    is_tail: bool,
) -> Mapping[str, Any]:
    if type(evidence) is not SequentialMoveInspectionEvidence or type(evidence.move) is not Move:
        raise _InspectionInvalid
    move = evidence.move
    try:
        move_metadata = validate_agent_run_sequential_move_metadata_payload(move.payload)
    except Exception as exc:
        raise _InspectionInvalid from exc
    if (
        move.run_id != run.id
        or move_metadata["invocation_id"] != metadata["invocation_id"]
        or move_metadata["binding_digest"] != metadata["binding_digest"]
        or move_metadata["delegation_id"] != metadata["delegation_id"]
        or move_metadata["delegation_scope_digest"] != metadata["delegation_scope_digest"]
        or move.move_type
        not in {
            SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
            SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
            SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
            SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
            SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
        }
    ):
        raise _InspectionInvalid
    if move.move_type in {
        SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
        SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    }:
        _validate_memory_item(evidence, is_tail=is_tail)
    elif move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        _validate_model_item(evidence, is_tail=is_tail)
    else:
        _validate_native_tool_item(evidence, is_tail=is_tail)
    state, validation, reason = _item_state(evidence)
    return AgentRunSequentialMoveInspectionItem(
        {
            "schema_id": SEQUENTIAL_MOVE_ITEM_SCHEMA_ID,
            "schema_version": 1,
            "move_id": move.id,
            "sequence": move.sequence,
            "move_type": move.move_type,
            "state": state,
            "selection_event_id": evidence.selection_event_id,
            "intent_event_id": evidence.intent_event_id,
            "started_event_id": evidence.started_event_id,
            "terminal_event_id": evidence.terminal_event_id,
            "trace_event_id": evidence.trace_event_id,
            "relation_id": evidence.relation_id,
            "validation_state": validation,
            "reason_code": reason,
        }
    ).payload


def _validate_memory_item(item: SequentialMoveInspectionEvidence, *, is_tail: bool) -> None:
    move = item.move
    if any(
        value is not None
        for value in (item.selection_event_id, item.started_event_id, item.trace_event_id)
    ):
        raise _InspectionInvalid
    if item.intent_event_id is None:
        raise _InspectionInvalid
    if move.state is MoveState.COMPLETED:
        if item.terminal_event_id is None or item.relation_id is None:
            raise _InspectionInvalid
    elif move.state is MoveState.RUNNING:
        if not is_tail or item.terminal_event_id is not None or item.relation_id is not None:
            raise _InspectionInvalid
    elif move.state is MoveState.FAILED:
        if (
            move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
            or not is_tail
            or item.relation_id is not None
        ):
            raise _InspectionInvalid
    else:
        raise _InspectionInvalid


def _validate_model_item(item: SequentialMoveInspectionEvidence, *, is_tail: bool) -> None:
    move = item.move
    if item.selection_event_id is None or item.intent_event_id is None:
        raise _InspectionInvalid
    if item.terminal_event_id is not None and item.started_event_id is None:
        raise _InspectionInvalid
    if item.trace_event_id is not None and item.terminal_event_id is None:
        raise _InspectionInvalid
    if move.state is MoveState.COMPLETED:
        if any(
            value is None
            for value in (
                item.started_event_id,
                item.terminal_event_id,
                item.trace_event_id,
                item.relation_id,
            )
        ):
            raise _InspectionInvalid
    elif move.state in {MoveState.RUNNING, MoveState.FAILED}:
        if not is_tail or item.relation_id is not None:
            raise _InspectionInvalid
    else:
        raise _InspectionInvalid


def _validate_native_tool_item(
    item: SequentialMoveInspectionEvidence,
    *,
    is_tail: bool,
) -> None:
    move = item.move
    if (
        move.move_type
        not in {
            SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
            SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
        }
        or item.intent_event_id is None
        or any(
            value is not None
            for value in (
                item.selection_event_id,
                item.started_event_id,
                item.terminal_event_id,
            )
        )
    ):
        raise _InspectionInvalid
    if move.state is MoveState.COMPLETED:
        if item.trace_event_id is None or item.relation_id is None:
            raise _InspectionInvalid
    elif move.state is MoveState.FAILED:
        if not is_tail or item.trace_event_id is None or item.relation_id is not None:
            raise _InspectionInvalid
    elif move.state is MoveState.RUNNING:
        if not is_tail or item.trace_event_id is not None or item.relation_id is not None:
            raise _InspectionInvalid
    else:
        raise _InspectionInvalid


def _item_state(item: SequentialMoveInspectionEvidence) -> tuple[str, str, str | None]:
    if item.move.state is MoveState.COMPLETED:
        return "completed", "valid", None
    if item.move.state is MoveState.FAILED:
        return "failed", "valid", "failed_tail"
    if item.move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        if item.trace_event_id is not None:
            reason = "model_move_terminalization_pending"
        elif item.terminal_event_id is not None:
            reason = "model_trace_pending"
        else:
            reason = "move_in_progress"
    else:
        reason = "move_in_progress"
    return "running", "incomplete", reason


def _validate_success_trace(event: Event | None, *, metadata: Mapping[str, Any]) -> Event | None:
    if event is None:
        return None
    try:
        parsed = parse_capability_invocation_trace_payload_union(event.payload)
    except Exception as exc:
        raise _InspectionInvalid from exc
    if (
        event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        or event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
        or event.actor_id != metadata["initiator"]["actor_id"]
        or parsed["invocation_id"] != metadata["invocation_id"]
        or parsed["invocation_state"] != "succeeded"
        or parsed["invocation_reason"] != CAPABILITY_INVOCATION_SUCCEEDED_REASON
        or parsed["command_name"] != AGENT_RUN_INVOKE_COMMAND
        or parsed["command_origin"] != metadata["initiator"]["command_origin"]
        or parsed["initiator"] != metadata["initiator"]
        or parsed["capability_name"] != AGENT_RUN_CAPABILITY_NAME
        or parsed["requested_provider_id"] != metadata["agent_provider_id"]
        or parsed["selected_provider_id"] != metadata["agent_provider_id"]
        or parsed["selected_provider_plugin_id"] != metadata["agent_provider_plugin_id"]
        or parsed["selected_capability_name"] != AGENT_RUN_CAPABILITY_NAME
        or parsed["selected_risk_class"] != "high"
        or parsed["provider_error_type"] is not None
        or parsed["provider_error_reason"] is not None
        or parsed["response_error"] is not None
        or parsed["payload_persisted"] is not False
        or parsed["response_data_persisted"] is not False
    ):
        raise _InspectionInvalid
    return event


def _validate_closure(
    event: Event | None,
    *,
    metadata: Mapping[str, Any],
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    moves: SequentialMovePrefixSummary,
) -> Event | None:
    if event is None:
        return None
    try:
        payload = validate_agent_run_sequential_terminal_closure_payload(event.payload)
    except Exception as exc:
        raise _InspectionInvalid from exc
    kind = payload.get("terminal_kind")
    event_type = (
        SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE
        if kind == "failed"
        else SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE
    )
    reasons = SEQUENTIAL_FAILURE_REASONS if kind == "failed" else SEQUENTIAL_CANCELLATION_REASONS
    if (
        kind not in {"failed", "cancelled"}
        or event.event_type != event_type
        or event.source != SEQUENTIAL_RUNTIME_EVENT_SOURCE
        or event.actor_id != metadata["agent_provider_plugin_id"]
        or payload.get("schema_id") != SEQUENTIAL_TERMINAL_CLOSURE_SCHEMA_ID
        or payload.get("schema_version") != 1
        or payload.get("invocation_id") != metadata["invocation_id"]
        or payload.get("job_id") != job.id
        or payload.get("run_id") != run.id
        or payload.get("initiator") != metadata["initiator"]
        or payload.get("agent_provider_id") != metadata["agent_provider_id"]
        or payload.get("agent_provider_plugin_id") != metadata["agent_provider_plugin_id"]
        or payload.get("execution_profile") != metadata["execution_profile"]
        or payload.get("binding_digest") != metadata["binding_digest"]
        or payload.get("authority_scope_digest") != metadata["authority_scope_digest"]
        or payload.get("delegation_id") != delegation.delegation_id
        or payload.get("delegation_scope_digest") != delegation.delegation_scope_digest
        or payload.get("delegation_revision_before_close") != delegation.revision - 1
        or payload.get("completed_prefix_count") != moves.completed_prefix_count
        or payload.get("reason_code") not in reasons
        or payload.get("worker_termination_proven") is not True
        or payload.get("outer_trace_recorded") is not False
        or payload.get("payload_persisted") is not False
        or payload.get("response_data_persisted") is not False
        or payload.get("tail_relation_id") is not None
        or payload.get("recorded_at") != delegation.terminal_at
    ):
        raise _InspectionInvalid
    _validate_closure_tail(payload, moves.failed_tail)
    return event


def _validate_closure_tail(
    payload: Mapping[str, Any],
    failed_tail: SequentialMoveInspectionEvidence | None,
) -> None:
    fields = (
        "tail_move_id",
        "tail_move_sequence",
        "tail_move_type",
        "tail_intent_event_id",
        "tail_terminal_event_id",
        "tail_trace_event_id",
    )
    if failed_tail is None:
        if any(payload.get(field) is not None for field in fields):
            raise _InspectionInvalid
        return
    expected = (
        failed_tail.move.id,
        failed_tail.move.sequence,
        failed_tail.move.move_type,
        failed_tail.intent_event_id,
        failed_tail.terminal_event_id,
        failed_tail.trace_event_id,
    )
    if tuple(payload.get(field) for field in fields) != expected:
        raise _InspectionInvalid


def _validate_observation(
    snapshot: SequentialInspectionSnapshot,
    *,
    metadata: Mapping[str, Any],
) -> str:
    mode = metadata["binding"]["memory_mode"]
    lane = snapshot.observation_lane_state
    if type(snapshot.observation_fact_count) is not int or snapshot.observation_fact_count < 0:
        raise _InspectionInvalid
    if mode == "disabled":
        if lane != "disabled" or snapshot.observation_fact_count != 0:
            raise _InspectionInvalid
    elif lane not in {"in_progress", "succeeded", "failed", "outcome_unknown", "not_recorded"}:
        raise _InspectionInvalid
    if (
        snapshot.job.state is JobState.RUNNING
        and mode == "bound"
        and (lane != "not_recorded" or snapshot.observation_fact_count != 0)
    ):
        raise _InspectionInvalid
    return lane


def _classification(
    snapshot: SequentialInspectionSnapshot,
    *,
    success: Event | None,
    closure: Event | None,
    active: SequentialMoveInspectionEvidence | None,
) -> tuple[str, str | None]:
    job, run, delegation = snapshot.job, snapshot.run, snapshot.delegation
    states = (job.state, run.state)
    if states == (JobState.COMPLETED, RunState.COMPLETED):
        if (
            not _terminal_shape(
                delegation,
                SequentialRunDelegationTerminalReason.RUN_COMPLETED,
            )
            or success is None
            or closure is not None
            or active is not None
            or snapshot.moves.failed_tail is not None
            or snapshot.success_trace_count != 1
            or snapshot.terminal_closure_count != 0
        ):
            raise _InspectionInvalid
        return "completed", None
    if states in {(JobState.FAILED, RunState.FAILED), (JobState.CANCELLED, RunState.CANCELLED)}:
        expected = (
            SequentialRunDelegationTerminalReason.RUN_FAILED
            if job.state is JobState.FAILED
            else SequentialRunDelegationTerminalReason.RUN_CANCELLED
        )
        expected_kind = "failed" if job.state is JobState.FAILED else "cancelled"
        if (
            not _terminal_shape(delegation, expected)
            or success is not None
            or closure is None
            or closure.payload["terminal_kind"] != expected_kind
            or active is not None
            or snapshot.success_trace_count != 0
            or snapshot.terminal_closure_count != 1
        ):
            raise _InspectionInvalid
        return (
            "failed" if job.state is JobState.FAILED else "cancelled",
            closure.payload["reason_code"],
        )
    if (
        states != (JobState.RUNNING, RunState.RUNNING)
        or success is not None
        or closure is not None
        or snapshot.success_trace_count != 0
        or snapshot.terminal_closure_count != 0
    ):
        raise _InspectionInvalid
    if delegation.state is SequentialRunDelegationState.QUARANTINED:
        return "outcome_unknown", "computer_effect_outcome_unknown"
    if snapshot.computer_effect_outcome_unknown:
        return "outcome_unknown", "computer_effect_outcome_unknown"
    if snapshot.role_effect_outcome_unknown or (
        active is not None and snapshot.worker_custody_state == "unproven"
    ):
        return "outcome_unknown", "role_effect_outcome_unknown"
    if snapshot.worker_custody_state == "unproven":
        return "outcome_unknown", "worker_custody_unproven"
    if snapshot.commit_or_readback_unknown:
        return "outcome_unknown", "commit_or_readback_unknown"
    if snapshot.worker_custody_state not in {"not_started_current", "active_current"}:
        raise _InspectionInvalid
    if delegation.state is SequentialRunDelegationState.REVOKED:
        return "running", "cancellation_in_progress"
    if delegation.state not in {
        SequentialRunDelegationState.ACTIVE,
        SequentialRunDelegationState.EXHAUSTED,
        SequentialRunDelegationState.EXPIRED,
    }:
        raise _InspectionInvalid
    return "running", "run_in_progress"


def _terminal_shape(
    delegation: SequentialRunDelegation,
    reason: SequentialRunDelegationTerminalReason,
) -> bool:
    return (
        delegation.state is SequentialRunDelegationState.CLOSED
        and delegation.terminal_reason is reason
        and delegation.active_operation_id is None
    )


def _require_uuid(value: str) -> str:
    if type(value) is not str:
        raise ValueError("job_id must be a canonical RFC 4122 UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError("job_id must be a canonical RFC 4122 UUID.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ValueError("job_id must be a canonical RFC 4122 UUID.")
    return value


def _invalid() -> SequentialAgentRunInspection:
    return SequentialAgentRunInspection(
        classification="invalid",
        reason_code="structural_invalid",
        record=None,
    )


def _unavailable() -> SequentialAgentRunInspection:
    return SequentialAgentRunInspection(
        classification="unavailable",
        reason_code="inspection_unavailable",
        record=None,
    )
