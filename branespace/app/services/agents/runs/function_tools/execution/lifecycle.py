"""Freeze acknowledged model/tool Move facts without closing their Run."""

from __future__ import annotations

from contextlib import contextmanager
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


def freeze_function_tool_lifecycle(
    *, model, journal, poisoned, outcome_unknown, cancellation_revoked, retained=()
):
    """Read back live acknowledged facts; never recover a lost acknowledgement.

    Counts refer to admitted Move attempts and their known completed returns.
    Pre-Move proposal refusals and other semantic operations are not Moves.
    The terminalizer still needs worker termination, Root currentness and its
    aggregate canonical fact check; this snapshot is not terminal authority.
    """
    if (
        type(model) is not FunctionToolModelMoves
        or type(journal) is not FunctionToolInvocationJournal
        or model._transactions is not journal._transactions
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
        records = read_function_tool_lifecycle_records(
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
def function_tool_lifecycle_readback(*, model, journal):
    """Read one exact model/tool history, without acquiring new callback authority."""
    if (
        model._transactions is not journal._transactions
        or model._storage is not journal._storage
        or model._history != journal._history
    ):
        raise ValueError("function_tool_lifecycle_storage_changed")
    with model._transactions.transaction() if model._storage is None else model._snapshot():
        model._require_storage()
        journal._require_storage()
        yield
        model._require_storage()
        journal._require_storage()


def read_function_tool_lifecycle_records(*, model, journal, retained=()):
    """Read back the exact acknowledged union owned by the serial callback services."""
    with function_tool_lifecycle_readback(model=model, journal=journal):
        records = list(model._records)
        for invocation_id, acknowledged in journal._records.items():
            if journal._store.get(invocation_id) != acknowledged:
                raise ValueError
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
        records = sorted(merged.values(), key=lambda record: record.move.sequence)
        moves = tuple(model._store.list_moves_for_run(model._bound.identity.run_id))
        if (
            model._calls != len(model._records)
            or tuple(record.move for record in records) != moves
            or any(move.sequence != ordinal for ordinal, move in enumerate(moves, 1))
            or any(move.state is MoveState.RUNNING for move in moves[:-1])
            or any(move.state is MoveState.FAILED for move in moves[:-1])
        ):
            raise ValueError
    return tuple(records)
