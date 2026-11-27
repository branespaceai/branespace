"""Fixed Web/Image intent tail inside the original admitted writer."""

from dataclasses import replace

from branespace.data_layer.common.agent_custody.currentness.parents import acquire_parents
from branespace.data_layer.common.agent_custody.model_start import fragments as _fragments
from branespace.data_layer.common.agent_custody.model_start.fragments import (
    MoveStartEvents,
    MoveStartPhase,
    start_move,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import same_canonical_facts
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.native_start import (
    FunctionToolNativeStartCommand,
    FunctionToolNativeStartResult,
)


def apply_native_move(session, command, *, scope, dialect):
    transactions = session.transactions
    admitted = transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase
        or admitted.session is not session
        or scope is None
        or admitted.scope is not scope
        or transactions._scope is not scope
    ):
        raise TransactionScopeError("Native intent requires its original admitted writer.")
    fixed = None
    try:
        admitted.require_unchanged(scope, admitted._initial)
        if type(command) is not FunctionToolNativeStartCommand:
            raise ValueError("function_tool_native_start_command_invalid")
        original = command
        command = command.detached_for_apply()
        if command.history != admitted.observation.history:
            raise TransactionScopeError("Native intent belongs to another admitted history.")
        fixed = MoveStartPhase(session, scope, admitted.observation, dialect)
        transactions._storage_phase = fixed
        _require_parents(session, command, dialect=dialect)
        fixed.require_admitted_checkpoint(admitted)
        result = _write(fixed, command)
        session._require_read_participants()
        witness = fixed.witness()
        fixed.close()
        transactions._storage_phase = admitted
        admitted.require_scope(scope)
        admitted._accepted = admitted, witness
        return replace(result, command=original)
    except BaseException:
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        transactions._storage_phase = admitted


def _require_parents(session, command, *, dialect):
    job, run, delegation, moves, prefix = acquire_parents(session, command, dialect=dialect)
    if (
        not same_canonical_facts((job, run, moves), (command.job, command.run, command.prefix))
        or delegation is None
        or delegation.scope.job_id != command.job.id
        or delegation.scope.run_id != command.run.id
        or delegation.revision != command.move_metadata["delegation_revision_at_admission"]
        or delegation.delegation_scope_digest != command.move_metadata["delegation_scope_digest"]
        or prefix is None
        or prefix.run_id != command.run.id
        or prefix.delegation_id != delegation.delegation_id
        or prefix.move_count != len(moves)
        or prefix.last_move_id != (None if not moves else moves[-1].id)
        or prefix.last_move_state != (None if not moves else moves[-1].state)
    ):
        raise TransactionScopeError("Native intent parents or complete prefix changed.")


def _write(phase, command):
    events = MoveStartEvents(phase)
    move, *recorded = start_move(
        phase,
        command,
        command.move_type,
        native=command_implementations_current(_COMMAND_IMPLEMENTATIONS),
    )
    if recorded:
        return FunctionToolNativeStartResult(command, move, *recorded)
    intent = events.append(
        event_type=SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
        actor_id=command.actor_id,
        source=SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
        payload=command.intent_payload(move.id),
    )
    return FunctionToolNativeStartResult(command, move, intent)


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(
    globals()
) + capture_command_implementations(vars(_fragments))
