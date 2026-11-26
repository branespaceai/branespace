"""Whole-prefix function-tool proof using the selected storage contracts."""

from collections import Counter
from dataclasses import replace

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_contracts import (
    SequentialTerminalIntegrityError,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_inventory import (
    _MEMORY_TYPES,
    _ROOT_TYPES,
    _correlated_inventories,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialInspectionStructuralInvalid,
)
from branespace.app.services.agents.runs.sequential.inspection.selected_facts import (
    inspection_move_chunks,
    move_rows,
    read_move_evidence,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    pending_computer_approval_matches_root,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    MoveState,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
)
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_MOVE_TYPE
from branespace.kernel.ports.extensions.runtime import RuntimeReadError, inspection_prefix
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.ports.tools.inspection import (
    FunctionToolMoveRows,
    FunctionToolRunReadError,
    FunctionToolRunRows,
)

from .selected_facts import (
    receipt_rows,
    receipt_source_ids,
)


def read_run_rows(storage, *, job_id, after_sequence, page_limit, validate_move):
    """Caller owns the coherent selected snapshot, including all subsequent validation."""
    try:
        return _read_run_rows(storage, job_id, after_sequence, page_limit, validate_move)
    except (
        ValueError,
        KeyError,
        TypeError,
        SequentialInspectionStructuralInvalid,
        SequentialTerminalIntegrityError,
    ):
        raise
    except RuntimeReadError:
        raise FunctionToolRunReadError("selected_inspection_read_unavailable") from None
    except Exception:
        raise FunctionToolRunReadError("selected_inspection_read_unavailable") from None


def _read_run_rows(storage, job_id, after_sequence, page_limit, validate_move):
    from .runs import _validate_move

    acquired = (
        inspection_prefix(storage.runtime, job_id) if validate_move is _validate_move else None
    )
    receipts = receipt_rows(storage, job_id, acquired=acquired)
    if receipts is None:
        return None
    metadata, run = receipts.job.payload, receipts.run
    # Read-only history retains ADR-159's fixed limit for pre-capture metadata.
    # Execution admission separately requires the reviewed capture.
    maximum_rounds = storage.agent_run_policy.read_captured(
        run_id=run.id
    ).policy.maximum_model_rounds
    prefix = storage.sequential_delegations.get_move_prefix(run.id)
    if prefix is None or prefix.delegation_id != receipts.delegation.delegation_id:
        raise ValueError("selected_inspection_prefix_missing")
    total = (
        storage.runtime.count_moves_for_run(run_id=run.id)
        if acquired is None
        else len(acquired.moves)
    )
    if type(total) is not int or not 0 <= total < 2**63 or total != prefix.move_count:
        raise ValueError("selected_inspection_count_invalid")
    tools = {record.move.id: record for record in receipts.invocations}
    sources = receipt_source_ids(receipts)
    source_ids, source_models = set(sources), {}
    page, count, completed, prior, states = [], 0, 0, None, Counter()
    model_count, computer_count, tool_ids, root_facts = 0, 0, [], set()
    prior_recall, memory_facts = None, set()
    for chunk in inspection_move_chunks(storage.runtime, run.id, acquired):
        if len(chunk) > 100:
            raise ValueError("selected_inspection_read_bound_exceeded")
        evidence = read_move_evidence(
            storage, chunk, invocation_id=metadata["invocation_id"], include_runtime=True
        )
        for move, observed in zip(chunk, evidence, strict=True):
            count += 1
            if (
                move.sequence != count
                or count > total
                or move.run_id != run.id
                or move.state not in {MoveState.RUNNING, MoveState.COMPLETED, MoveState.FAILED}
                or prior is not None
                and prior.move.state is not MoveState.COMPLETED
            ):
                raise ValueError("selected_inspection_prefix_invalid")
            states[(move.move_type, move.state)] += 1
            runtime = observed.runtime
            tool, role = None, None
            if move.move_type == TOOL_INVOCATION_MOVE_TYPE:
                tool = tools[move.id]
                if tool.move != move:
                    raise ValueError("selected_inspection_tool_move_invalid")
                tool_ids.append(move.id)
            elif move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
                model_count += 1
                if model_count > maximum_rounds:
                    raise ValueError("selected_inspection_model_limit")
                role = move_rows(
                    storage,
                    move,
                    observed,
                    prior_computer_count=computer_count,
                    prior_recall=prior_recall,
                )
                if move.id in source_ids:
                    source_models[move.id] = role
            elif move.move_type in {
                SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
                COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
            }:
                role = move_rows(storage, move, observed, prior_computer_count=computer_count)
            elif move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
                if prior_recall is not None:
                    raise ValueError("selected_inspection_repeated_memory_recall")
                role = move_rows(
                    storage,
                    move,
                    observed,
                    prior_computer_count=computer_count,
                )
                memory_facts.update(event.id for event in role.events)
            elif move.move_type in {
                SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
                SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
            }:
                role = move_rows(storage, move, observed, prior_computer_count=computer_count)
            else:
                raise FunctionToolRunReadError("selected_inspection_role_unavailable")
            if role is not None:
                root_facts.update(e.id for e in role.events if e.event_type in _ROOT_TYPES)
            bundle = FunctionToolMoveRows(move, runtime, role, tool)
            validate_move(bundle, receipts=receipts, prior=prior)
            if move.move_type == SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE:
                prior_recall = move
            computer_count += move.move_type == SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE
            completed += move.state is MoveState.COMPLETED
            if move.sequence > after_sequence and len(page) < page_limit:
                page.append(bundle)
            prior = bundle
    if (
        prefix.move_count != count
        or prefix.last_move_id != (None if prior is None else prior.move.id)
        or prefix.last_move_state != (None if prior is None else prior.move.state)
        or tool_ids != [record.move.id for record in receipts.invocations]
        or set(source_models) != source_ids
    ):
        raise ValueError("selected_inspection_prefix_changed")
    receipts = replace(receipts, source_models=tuple(source_models[key] for key in sources))
    actual_root, actual_memory, job_states, run_states, successes, closures = (
        _correlated_inventories(
            storage.events,
            (
                (
                    len(root_facts),
                    EventReadWindow(_ROOT_TYPES, 256, invocation_id=metadata["invocation_id"]),
                ),
                (
                    len(memory_facts),
                    EventReadWindow(
                        _MEMORY_TYPES,
                        256,
                        parent_operation_id=metadata["invocation_id"],
                        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                    ),
                ),
                (None, EventReadWindow((JOB_STATE_CHANGED_EVENT_TYPE,), 3, job_id=receipts.job.id)),
                (None, EventReadWindow((RUN_STATE_CHANGED_EVENT_TYPE,), 3, run_id=run.id)),
                (
                    None,
                    EventReadWindow(
                        (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
                        2,
                        invocation_id=metadata["invocation_id"],
                    ),
                ),
                (
                    None,
                    EventReadWindow(
                        (
                            SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
                            SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
                        ),
                        2,
                        invocation_id=metadata["invocation_id"],
                    ),
                ),
            ),
        )
    )
    if {event.id for event in actual_root} != root_facts:
        raise ValueError("selected_inspection_outer_facts_invalid")
    if {event.id for event in actual_memory} != memory_facts:
        raise ValueError("selected_inspection_memory_facts_invalid")
    pending_approval = storage.sequential_computer_approvals.get_nonterminal_for_run(run.id)
    if pending_approval is not None and not pending_computer_approval_matches_root(
        pending_approval,
        job=receipts.job,
        run=run,
        delegation=receipts.delegation,
        next_callback_ordinal=count + 1,
    ):
        raise ValueError("selected_inspection_computer_approval_invalid")
    return FunctionToolRunRows(
        receipts=receipts,
        turn=storage.function_tool_turns.for_run(job_id=receipts.job.id, run_id=run.id),
        move_count=total,
        completed_count=completed,
        completed_computer_count=states[
            (SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE, MoveState.COMPLETED)
        ],
        running_computer_count=states[(SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE, MoveState.RUNNING)],
        move_state_counts=tuple((kind, state, value) for (kind, state), value in states.items()),
        page=tuple(page),
        tail=prior,
        next_after_sequence=page[-1].move.sequence
        if page and page[-1].move.sequence < count
        else None,
        job_state_events=job_states,
        run_state_events=run_states,
        success_events=successes,
        closure_events=closures,
    )
