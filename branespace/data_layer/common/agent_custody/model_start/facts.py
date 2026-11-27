"""Acquire the model claim's facts once under its original serialized writer."""

from types import SimpleNamespace
from uuid import UUID

from branespace.data_layer.common.agent_custody.currentness.parents import acquire_parents
from branespace.data_layer.common.agent_custody.model_start.fragments import MoveStartPhase
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.model_start import FunctionToolModelStartFacts


def prepare_model_start(session, *, job_id, run_id, delegation_id, scope, dialect):
    transactions = session.transactions
    admitted = transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase
        or admitted.session is not session
        or scope is None
        or admitted.scope is not scope
        or transactions._scope is not scope
        or getattr(admitted, "_model_start_facts", None) is not None
    ):
        raise TransactionScopeError("Model claim facts require their original writer.")
    fixed = None
    try:
        for value in (job_id, run_id, delegation_id):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("Model claim facts require exact identifiers.")
        admitted.require_unchanged(scope, admitted._initial)
        from .inputs import claim_reads

        owned = claim_reads(session, scope)
        parents = None if owned is None else owned.parents(job_id, run_id, delegation_id)
        rows = None if owned is None else owned.model_start_rows()
        fixed = MoveStartPhase(session, scope, admitted.observation, dialect)
        transactions._storage_phase = fixed
        if rows is not None:
            moves, captured, current = rows.read(session, parents)
            job, run, delegation = parents
            if not rows.eligible(session):
                raise TransactionScopeError("Model claim acquisition dispatch changed.")
        else:
            head = session.sequential_delegations.get_move_prefix(run_id)
            if head is None or head.delegation_id != delegation_id or head.run_id != run_id:
                raise TransactionScopeError("Model claim has no canonical prefix.")
            selectors = SimpleNamespace(
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                prefix_read_limit=head.move_count + 1,
            )
            if parents is None:
                job, run, delegation, moves, prefix = acquire_parents(
                    session, selectors, dialect=dialect
                )
            else:
                from branespace.data_layer.common.agent_custody.currentness.parents import (
                    acquire_model_prefix,
                )

                moves, prefix = acquire_model_prefix(session, selectors, dialect=dialect)
                job, run, delegation = parents
            if (
                prefix != head
                or head.move_count != len(moves)
                or head.last_move_id != (None if not moves else moves[-1].id)
                or head.last_move_state != (None if not moves else moves[-1].state)
            ):
                raise TransactionScopeError("Model claim prefix contradicts its canonical summary.")
            captured = session.agent_run_policy.read_captured(run_id=run_id, require_capture=True)
            current = session.agent_run_policy.inspect()
        facts = FunctionToolModelStartFacts(
            admitted.observation.history,
            job,
            run,
            delegation,
            moves,
            captured,
            current,
        )
        session._require_read_participants()
        fixed.require_admitted_checkpoint(admitted)
        # The host gets detached values. Apply compares against this writer's
        # private copy and the same native witness, not another SQL observation.
        admitted._model_start_facts = detached(facts)
        return facts
    except BaseException:
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        transactions._storage_phase = admitted
