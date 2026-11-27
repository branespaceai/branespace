"""Invocation parents and private turn in the caller's exact admitted phase."""

from threading import get_ident

from branespace.data_layer.common.agent_custody.currentness.invocation_graph import (
    InvocationGraphAdapter,
    acquire_private_invocation,
)
from branespace.data_layer.common.agent_custody.currentness.parents import (
    acquire_invocation_parents,
)
from branespace.data_layer.common.agent_custody.currentness.turns import acquire_private_turn
from branespace.data_layer.common.transactions.observations import (
    _admitted_original_phase,
    detached,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import (
    FunctionToolInvocationCurrentnessFacts,
    FunctionToolInvocationCurrentnessRequest,
)


def read_invocation_currentness(
    session, request, *, scope, dialect, graph_adapter, checkpoint=None
):
    if type(request) is not FunctionToolInvocationCurrentnessRequest:
        raise ValueError("function_tool_invocation_request_invalid")
    request.__post_init__()
    transactions, connection = session.transactions, session._connection
    history, revision = session._expected_history, session._expected_revision
    phase, thread = transactions._storage_phase, get_ident()
    expected_identity = getattr(session, "_expected_identity", None)
    store_id = getattr(session, "_expected_store_id", None)
    if (
        type(history) is not CoreHistoryAdmission
        or type(revision) is not CoreStorageRevision
        or revision.identity != history.identity
        or history != request.history
        or transactions._connection is not connection
        or scope is None
        and phase is None
        or transactions._scope is not scope
    ):
        raise TransactionScopeError("Invocation facts require the original selected phase.")
    revision.__post_init__()
    initial, admission = _admitted_original_phase(session, scope, phase, history, revision)
    fixed = (
        phase is not None
        and type(graph_adapter) is InvocationGraphAdapter
        and graph_adapter.fixed_readers(session)
    )
    original = (
        (phase.read_checkpoint(scope) if fixed else transactions.phase_checkpoint(scope))
        if checkpoint is None
        else checkpoint
    )
    if phase is not None and original != initial:
        raise TransactionScopeError("Invocation facts require their unchanged initial admission.")
    if checkpoint is not None:
        transactions.require_phase_unchanged(scope, original)
    session.require_participants(scope)
    graph = graph_adapter.acquire(session, request, scope=scope)
    joined = (
        NotImplemented
        if graph is NotImplemented
        else acquire_private_invocation(session, graph, request)
    )
    if joined is NotImplemented:
        job, run, delegation = acquire_invocation_parents(session, request, dialect=dialect)
        turn = session.function_tool_turns.for_run(job_id=request.job_id, run_id=request.run_id)
        identity = session.local_identity.read()
        private, ownership = None, None
    else:
        job, run, delegation = graph.parents
        turn, identity = graph.turn, graph.identity
        private, ownership = joined
    if joined is NotImplemented and turn is not None and identity is not None:
        actual = turn.turn
        if (
            actual.turn_id,
            actual.conversation_id,
            actual.accepted_event_sequence,
            actual.execution_profile,
        ) != (
            request.turn_id,
            request.conversation_id,
            request.accepted_event_sequence,
            request.execution_profile,
        ):
            raise TransactionScopeError("Invocation turn changed its exact selector.")
        private, ownership = acquire_private_turn(
            session,
            turn,
            conversation_id=request.conversation_id,
            accepted_event_sequence=request.accepted_event_sequence,
            execution_profile=request.execution_profile,
            principal=PrincipalScope(identity.principal_id, identity.private_space_id),
        )
    session.require_participants(scope)
    if (
        session.transactions is not transactions
        or session._connection is not connection
        or session._expected_history is not history
        or session._expected_revision is not revision
        or getattr(session, "_expected_identity", None) is not expected_identity
        or getattr(session, "_expected_store_id", None) is not store_id
        or transactions._storage_phase is not phase
        or get_ident() != thread
        or phase is not None
        and (phase._initial is not initial or phase.observation is not admission)
    ):
        raise TransactionScopeError("Invocation facts changed their original owner.")
    _admitted_original_phase(session, scope, phase, history, revision)
    if fixed:
        if not graph_adapter.fixed_readers(session):
            raise TransactionScopeError("Invocation facts changed their fixed native readers.")
        phase.require_read_unchanged(scope, original)
    else:
        transactions.require_phase_unchanged(scope, original)
    result = detached(
        FunctionToolInvocationCurrentnessFacts(
            request,
            history,
            revision,
            job,
            run,
            delegation,
            identity,
            ownership,
            turn,
            private,
        )
    )
    from branespace.data_layer.common.agent_custody.model_start.inputs import remember_claim_parents

    remember_claim_parents(session, scope, result)
    return result
