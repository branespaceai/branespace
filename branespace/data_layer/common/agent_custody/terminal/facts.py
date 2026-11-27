"""Acquire terminal roots and the exact bounded Move prefix once per writer."""

from types import SimpleNamespace
from uuid import UUID

from branespace.data_layer.common.agent_custody.currentness.parents import acquire_parents
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    poison_failed_fragment,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunTerminalFacts,
    SequentialRunTerminalFactsInvalid,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def prepare_sequential_terminal(
    session, *, job_id, run_id, delegation_id, expected_move_count, scope, dialect
):
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or scope is None
        or phase.scope is not scope
        or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Terminal facts require their original admitted writer.")
    with poison_failed_fragment(phase):
        if hasattr(phase, "_terminal_facts"):
            raise TransactionScopeError("Terminal facts were already acquired in this writer.")
        for value in (job_id, run_id, delegation_id):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("Terminal facts require exact identifiers.")
        if type(expected_move_count) is not int or not 0 <= expected_move_count < 2**31 - 1:
            raise ValueError("Terminal facts require a bounded Move prefix.")
        phase.require_unchanged(scope, phase._initial)
        request = SimpleNamespace(
            job_id=job_id,
            run_id=run_id,
            delegation_id=delegation_id,
            prefix_read_limit=expected_move_count + 1,
        )
        job, run, delegation, moves, prefix = acquire_parents(session, request, dialect=dialect)
        if (
            prefix is None
            or prefix.delegation_id != delegation_id
            or prefix.run_id != run_id
            or prefix.move_count != len(moves)
            or len(moves) != expected_move_count
            or prefix.last_move_id != (moves[-1].id if moves else None)
            or prefix.last_move_state != (moves[-1].state if moves else None)
        ):
            raise SequentialRunTerminalFactsInvalid(
                "Terminal Move prefix differs from its captured lifecycle."
            )
        facts = SequentialRunTerminalFacts(phase.observation.history, job, run, delegation, moves)
        session._require_read_participants()
        phase.require_unchanged(scope, phase._initial)
        phase._terminal_facts = detached(facts)
        return facts
