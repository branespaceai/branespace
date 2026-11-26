"""Additive, metadata-only function-tool Run inspection without execution custody."""

from __future__ import annotations

from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    _receipt_page_from_rows,
)
from branespace.app.services.agents.runs.function_tools.inspection.selected import read_run_rows
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    function_tool_run_turn_summary,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.delegation_integrity import (
    inspection_sequential_delegation_revision_is_consistent,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialMovePrefixSummary,
    _terminal_shape,
    _validate_closure,
    _validate_success_trace,
)
from branespace.app.services.agents.runs.sequential.inspection.move_facts import _move_evidence
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    JobState,
    MoveState,
    RunState,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    SIGNED_64_MAX,
    require_correlation_id,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.tools.inspection import FunctionToolRunReadError


def inspect_function_tool_run(
    *, home, job_id, storage_provider, after_sequence=0, page_limit=256, expected_history=None
):
    if storage_provider is None:
        raise TypeError("function-tool inspection requires selected storage.")
    require_correlation_id(job_id)
    if (
        type(after_sequence) is not int
        or not 0 <= after_sequence <= SIGNED_64_MAX
        or type(page_limit) is not int
        or not 1 <= page_limit <= 256
    ):
        raise ValueError("function_tool_inspection_page_invalid")
    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            return inspect_function_tool_run_in_storage(
                storage,
                home=home,
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                expected_history=expected_history,
            )
    except FunctionToolRunReadError, CoreStorageUnavailable, ConversationStorageError:
        return _response("unavailable", "function_tool_inspection_unavailable", None)
    except Exception:
        return _response("structural_invalid", "function_tool_inspection_structural_invalid", None)


def inspect_function_tool_run_in_storage(
    storage, *, home, job_id, after_sequence=0, page_limit=256, expected_history=None, scope=None
):
    """Prove the complete Run in the caller's coherent snapshot or writer."""
    require_correlation_id(job_id)
    if (
        type(after_sequence) is not int
        or not 0 <= after_sequence <= SIGNED_64_MAX
        or type(page_limit) is not int
        or not 1 <= page_limit <= 256
    ):
        raise ValueError("function_tool_inspection_page_invalid")
    history = storage.history.require_current(
        (storage.admitted_history if expected_history is None else expected_history), scope=scope
    )
    rows = read_function_tool_run_rows_in_storage(
        storage, home=home, job_id=job_id, after_sequence=after_sequence, page_limit=page_limit
    )
    result = None if rows is None else _inspect_rows(rows)
    storage.history.require_current(history, scope=scope)
    return result


def read_function_tool_run_rows_in_storage(
    storage, *, home, job_id, after_sequence=0, page_limit=256
):
    """Compose complete evidence inside the caller-owned coherent snapshot."""
    return read_run_rows(
        storage,
        job_id=job_id,
        after_sequence=after_sequence,
        page_limit=page_limit,
        validate_move=_validate_move,
    )


def _inspect_rows(rows):
    root = rows.receipts
    metadata, job, run, delegation = root.job.payload, root.job, root.run, root.delegation
    receipts = _receipt_page_from_rows(root, page_limit=MAX_PROPOSALS)
    _validate_state_events(
        rows.job_state_events,
        event_type=JOB_STATE_CHANGED_EVENT_TYPE,
        identity={"job_id": job.id},
        state=job.state.value,
        actor=metadata["initiator"]["actor_id"],
        after=root.root_events[0].sequence,
    )
    _validate_state_events(
        rows.run_state_events,
        event_type=RUN_STATE_CHANGED_EVENT_TYPE,
        identity={"run_id": run.id, "job_id": job.id},
        state=run.state.value,
        actor=metadata["agent_provider_plugin_id"],
        after=root.root_events[1].sequence,
    )
    tail = rows.tail
    active = tail if tail is not None and tail.move.state is MoveState.RUNNING else None
    failed = tail if tail is not None and tail.move.state is MoveState.FAILED else None
    active_computer = (
        active.role.computer_operation.payload["operation_id"]
        if active is not None
        and active.role is not None
        and active.role.computer_operation is not None
        else None
    )
    if not inspection_sequential_delegation_revision_is_consistent(
        delegation,
        completed_computer_count=rows.completed_computer_count,
        running_computer_count=rows.running_computer_count,
        active_computer_operation_id=active_computer,
    ):
        raise ValueError
    if len(rows.success_events) > 1 or len(rows.closure_events) > 1:
        raise ValueError
    success = _validate_success_trace(next(iter(rows.success_events), None), metadata=metadata)
    failed_evidence = (
        None
        if failed is None
        else _move_evidence(failed.role, metadata=metadata, delegation=delegation)
    )
    closure = _validate_closure(
        next(iter(rows.closure_events), None),
        metadata=metadata,
        job=job,
        run=run,
        delegation=delegation,
        moves=SequentialMovePrefixSummary(
            observed_total=rows.move_count,
            completed_prefix_count=rows.completed_count,
            failed_tail=failed_evidence,
            active_move=None,
            items=(),
            next_after_sequence=None,
        ),
    )
    classification, reason = _classification(
        rows, success=success, closure=closure, active=active, failed=failed
    )
    terminal_event = success if success is not None else closure
    if classification != "running":
        sources = {event.payload["source_model_move_id"] for event in root.rejections}
        if any(
            approval.payload["state"] in {"prepared", "approved"}
            or approval.payload["state"] != "consumed"
            and approval.payload["source_model_move_id"] not in sources
            for approval in root.approvals
        ):
            raise ValueError
        if (
            tail is not None
            and terminal_event.sequence <= tail.runtime_events[-1].sequence
            or terminal_event.sequence >= rows.run_state_events[-1].sequence
            or terminal_event.sequence >= rows.job_state_events[-1].sequence
            or any(event.sequence >= terminal_event.sequence for event in root.rejections)
        ):
            raise ValueError
    link = {
        item["move_id"]: item["sequence"] for item in receipts.items if item["move_id"] is not None
    }
    unresolved = _unresolved_intent(active)
    classification, turn_summary = function_tool_run_turn_summary(
        rows.turn, root=root, tail=tail, classification=classification
    )
    if (
        terminal_event is not None
        and turn_summary["turn_terminal_event_id"] is not None
        and terminal_event.sequence >= rows.turn.lifecycle[-1].sequence
    ):
        raise ValueError("function_tool_turn_terminal_precedes_run_closure")
    if classification == "outcome_unknown":
        reason = (
            "tool_effect_outcome_unknown"
            if turn_summary["quarantined_resource"] is not None
            else "turn_execution_outcome_unknown"
        )
    return _response(
        classification,
        reason,
        {
            "job_id": job.id,
            "run_id": run.id,
            "invocation_id": metadata["invocation_id"],
            "execution_profile": metadata["execution_profile"],
            "binding_digest": metadata["binding_digest"],
            "job_state": job.state.value,
            "run_state": run.state.value,
            "delegation_id": delegation.delegation_id,
            "delegation_state": delegation.state.value,
            "delegation_revision": delegation.revision,
            "move_count": rows.move_count,
            "active_move_id": None if active is None else active.move.id,
            "active_move_sequence": None if active is None else active.move.sequence,
            "success_trace_event_id": None if success is None else success.id,
            "terminal_closure_event_id": None if closure is None else closure.id,
            "known_attempt_count": receipts.known_attempt_count,
            "known_unsuccessful_count": receipts.known_unsuccessful_count,
            "completed_with_tool_limitations": classification == "completed"
            and receipts.known_unsuccessful_count > 0,
            "unresolved_tool_intent": unresolved,
            **turn_summary,
            "moves": {
                "items": [
                    {
                        "move_id": item.move.id,
                        "sequence": item.move.sequence,
                        "move_type": item.move.move_type,
                        "state": item.move.state.value,
                        "metadata": item.move.payload,
                        "receipt_sequence": link.get(item.move.id),
                        "created_at": item.move.created_at,
                        "updated_at": item.move.updated_at,
                    }
                    for item in rows.page
                ],
                "next_after_sequence": rows.next_after_sequence,
            },
            "receipts": {
                "items": list(receipts.items),
                "next_after_sequence": receipts.next_after_sequence,
            },
        },
    )


def _classification(rows, *, success, closure, active, failed):
    job, run, delegation = rows.receipts.job, rows.receipts.run, rows.receipts.delegation
    states = job.state, run.state
    if states == (JobState.RUNNING, RunState.RUNNING):
        if (
            success is not None
            or closure is not None
            or delegation.state is SequentialRunDelegationState.CLOSED
        ):
            raise ValueError
        # A read has no live worker custody. An unsettled dispatch alone does
        # not assert terminal turn uncertainty or invent a known settlement.
        return "running", "run_in_progress"
    known = {
        (JobState.COMPLETED, RunState.COMPLETED): (
            "completed",
            SequentialRunDelegationTerminalReason.RUN_COMPLETED,
        ),
        (JobState.FAILED, RunState.FAILED): (
            "failed",
            SequentialRunDelegationTerminalReason.RUN_FAILED,
        ),
        (JobState.CANCELLED, RunState.CANCELLED): (
            "cancelled",
            SequentialRunDelegationTerminalReason.RUN_CANCELLED,
        ),
    }
    if states not in known or active is not None:
        raise ValueError
    classification, terminal_reason = known[states]
    if not _terminal_shape(delegation, terminal_reason):
        raise ValueError
    if classification == "completed":
        if success is None or closure is not None or failed is not None or rows.move_count == 0:
            raise ValueError
        return classification, None
    if success is not None or closure is None or closure.payload["terminal_kind"] != classification:
        raise ValueError
    return classification, closure.payload["reason_code"]


def _validate_move(bundle, *, receipts, prior):
    move, metadata = bundle.move, receipts.job.payload
    actor = (
        metadata["initiator"]["actor_id"]
        if move.move_type == TOOL_INVOCATION_MOVE_TYPE
        else metadata["agent_provider_plugin_id"]
    )
    values = bundle.runtime_events
    if len(values) not in {2, 3}:
        raise ValueError
    created = values[0]
    after = receipts.root_events[1].sequence if prior is None else prior.runtime_events[-1].sequence
    if (
        created.event_type != MOVE_CREATED_EVENT_TYPE
        or created.actor_id != actor
        or created.source != RUNTIME_EVENT_SOURCE
        or created.sequence <= after
        or created.payload
        != {
            "move_id": move.id,
            "run_id": move.run_id,
            "sequence": move.sequence,
            "move_type": move.move_type,
            "state": "pending",
            "payload": move.payload,
        }
    ):
        raise ValueError
    _validate_state_events(
        values[1:],
        event_type=MOVE_STATE_CHANGED_EVENT_TYPE,
        identity={"move_id": move.id, "run_id": move.run_id},
        state=move.state.value,
        actor=actor,
        after=created.sequence,
        initial="pending",
    )
    if bundle.role is not None:
        _move_evidence(bundle.role, metadata=metadata, delegation=receipts.delegation)
    elif bundle.tool is None or bundle.tool.move != move:
        raise ValueError


def _validate_state_events(events, *, event_type, identity, state, actor, after, initial="queued"):
    expected = ("running",) if state == "running" else ("running", state)
    if state not in {"running", "completed", "failed", "cancelled"} or len(events) != len(expected):
        raise ValueError
    for event, new_state in zip(events, expected, strict=True):
        if (
            event.event_type != event_type
            or event.source != RUNTIME_EVENT_SOURCE
            or event.actor_id != actor
            or event.sequence <= after
            or event.payload != {**identity, "from_state": initial, "to_state": new_state}
        ):
            raise ValueError
        initial, after = new_state, event.sequence


def _unresolved_intent(active):
    if active is None or active.tool is None:
        return None
    record = active.tool
    approval = record.reservation.approval.payload
    return {
        "invocation_id": record.reservation.payload["invocation_id"],
        "move_id": record.move.id,
        "source_model_move_id": approval["source_model_move_id"],
        "binding_digest": approval["saved_profile_tool_binding_digest"],
        "source_class": approval["source_class"],
        "connection_binding_digest": approval["connection_binding_digest"],
        "reservation_event_id": record.reservation_event_id,
        "dispatch_event_id": record.dispatch_event_id,
    }


def _response(classification, reason_code, record):
    # Every role and receipt is already validated and the page has at most
    # 256 Moves. Tool-argument node limits do not apply to an inspection page.
    result = freeze_json_like(
        {
            "schema_id": "agent.run.sequential.function_tool_inspection.v1",
            "schema_version": 1,
            "classification": classification,
            "reason_code": reason_code,
            "record": record,
        }
    )
    if len(canonical_json_bytes(result)) > 8 * 1024 * 1024:
        raise ValueError("function_tool_inspection_page_limit_exceeded")
    return result
