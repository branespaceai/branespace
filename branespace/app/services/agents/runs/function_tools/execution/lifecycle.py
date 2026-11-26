"""Freeze acknowledged model/tool Move facts without closing their Run."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from threading import get_ident

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleSnapshot,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRecord,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.values.primitives import MAX_TOOL_CALLS


def freeze_function_tool_lifecycle(
    *, model, journal, poisoned, outcome_unknown, cancellation_revoked, retained=()
):
    """Freeze existing acknowledgements without acquiring terminal authority.

    Counts refer to admitted Move attempts and their known completed returns.
    Pre-Move proposal refusals and other semantic operations are not Moves.
    The terminalizer still needs worker termination, Root currentness and its
    aggregate canonical fact check; this snapshot is not terminal authority.
    """
    if (
        type(model) is not FunctionToolModelMoves
        or type(journal) is not FunctionToolInvocationJournal
        or model._storage is not journal._storage
        or model._history != journal._history
        or model._bound.identity.run_id != journal._run_id
        or model._bound.identity.worker_generation_id != journal._worker_generation
        or model._bound.document.function_tool_bindings != journal._bindings
        or model._thread != get_ident()
        or journal._thread != get_ident()
        or model._busy
        or journal._busy
        or not model._closed
        or any(type(flag) is not bool for flag in (poisoned, outcome_unknown, cancellation_revoked))
    ):
        raise SequentialMoveOutcomeUnknown("function_tool_lifecycle_custody_unavailable")
    try:
        records = acknowledged_function_tool_lifecycle_records(
            model=model, journal=journal, retained=retained
        )
        moves = tuple(record.move for record in records)
        return SequentialMoveLifecycleSnapshot(
            callback_attempt_count=len(records),
            callback_return_count=sum(move.state is MoveState.COMPLETED for move in moves),
            records=tuple(records),
            poisoned=poisoned,
            outcome_unknown=outcome_unknown
            or any(move.state is MoveState.RUNNING for move in moves),
            cancellation_revoked=cancellation_revoked,
        )
    except Exception:
        raise SequentialMoveOutcomeUnknown("function_tool_lifecycle_readback_unknown") from None


@contextmanager
def function_tool_lifecycle_readback(*, model, journal, storage_phase=None):
    """Read one exact model/tool history, without acquiring new callback authority."""
    if model._storage is not journal._storage or model._history != journal._history:
        raise ValueError("function_tool_lifecycle_storage_changed")
    context = model._snapshot() if storage_phase is None else nullcontext(storage_phase)
    with context as phase:
        model._require_storage(phase)
        journal._require_storage(phase)
        yield phase
        model._require_storage(phase)
        journal._require_storage(phase)


def read_function_tool_lifecycle_records(
    *, model, journal, retained=(), storage_phase=None, parents=None
):
    """Read back the exact acknowledged union owned by the serial callback services."""
    with function_tool_lifecycle_readback(
        model=model, journal=journal, storage_phase=storage_phase
    ) as phase:
        records = acknowledged_function_tool_lifecycle_records(
            model=model, journal=journal, retained=retained
        )
        invocations = phase.session.tool_invocations
        identities = tuple(journal._records)
        if identities:
            read_set = getattr(invocations, "get_many", None)
            if callable(read_set) and 1 < len(identities) <= MAX_TOOL_CALLS:
                if read_set(identities) != tuple(journal._records.values()):
                    raise ValueError("function_tool_lifecycle_invocation_changed")
            elif any(
                invocations.get(identity) != journal._records[identity] for identity in identities
            ):
                raise ValueError("function_tool_lifecycle_invocation_changed")
        store = phase.session.runtime
        if parents is None:
            moves = tuple(store.list_moves_for_run(model._bound.identity.run_id))
        else:
            job, run = parents
            if run.id != model._bound.identity.run_id:
                raise ValueError("function_tool_lifecycle_parent_changed")
            acquire = getattr(type(store), "get_job_run_moves", None)
            observed = (
                acquire(store, job.id, run.id, prefix_limit=len(records) + 1)
                if callable(acquire)
                else NotImplemented
            )
            if observed is NotImplemented:
                return NotImplemented
            observed_job, observed_run, moves = observed
            if (observed_job, observed_run) != parents:
                raise ValueError("function_tool_lifecycle_parent_changed")
        if tuple(record.move for record in records) != moves:
            raise ValueError
    return records


def acknowledged_function_tool_lifecycle_records(*, model, journal, retained=()):
    """Compose existing acknowledgements for staging; never authorize delivery.

    Delivery and terminal readback compare these records with fresh durable
    state. Missing acknowledgements cannot be manufactured by a later read.
    """
    if model._storage is not journal._storage or model._history != journal._history:
        raise ValueError("function_tool_lifecycle_storage_changed")
    records = list(model._records)
    for invocation_id, acknowledged in journal._records.items():
        role = SequentialMoveRole.TOOL_INVOCATION
        records.append(
            SequentialMoveRecord(
                callback_ordinal=acknowledged.move.sequence,
                role=role,
                move=acknowledged.move,
                intent=SequentialMoveIntentEvidence(
                    role=role, intent_event_id=acknowledged.reservation_event_id
                ),
                terminal=None
                if acknowledged.settlement is None
                else SequentialMoveTerminalEvidence(
                    role=role,
                    terminal_event_ids=(acknowledged.settlement_event_id,),
                    relation_id=invocation_id,
                ),
            )
        )
    merged = {record.move.id: record for record in records}
    for record in retained:
        if type(record) is not SequentialMoveRecord or (
            record.move.id in merged and merged[record.move.id] != record
        ):
            raise ValueError("function_tool_retained_prefix_changed")
        merged[record.move.id] = record
    records = tuple(sorted(merged.values(), key=lambda record: record.move.sequence))
    moves = tuple(record.move for record in records)
    if (
        model._calls != len(model._records)
        or any(move.sequence != ordinal for ordinal, move in enumerate(moves, 1))
        or any(move.state in (MoveState.RUNNING, MoveState.FAILED) for move in moves[:-1])
    ):
        raise ValueError("function_tool_acknowledged_prefix_incomplete")
    return records
