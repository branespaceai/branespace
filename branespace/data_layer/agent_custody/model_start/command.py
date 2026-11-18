"""One closed, serialized model Move start; no application callback enters it."""

from dataclasses import replace

from branespace.data_layer.agent_custody.model_start import fragments as _fragments
from branespace.data_layer.agent_custody.model_start.fragments import (
    MoveStartEvents,
    MoveStartPhase,
    MoveStartRuntime,
)
from branespace.data_layer.agent_custody.terminal.model_settlement import ModelSettlementAdapter
from branespace.data_layer.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.transactions.observations import (
    prompt_domain_command,
)
from branespace.data_layer.transactions.observations import (
    same_canonical_facts as _same_facts,
)
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.model_start import (
    FunctionToolModelStartCommand,
    FunctionToolModelStartFacts,
    FunctionToolModelStartResult,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService


def apply_model_move(session, command, *, scope, dialect, write_program=None):
    """Apply inside the caller's exact admitted writer; return provisional facts.

    No private writer-exit seal survives this method. The outer owner performs
    its ordinary confirmation, commit and transport cleanup before publication.
    A failed apply permanently closes that outer phase even if its caller catches
    the failure, so partially written facts cannot commit through a normal exit.
    """
    transactions = session.transactions
    admitted = transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase or admitted.session is not session
        or scope is None or admitted.scope is not scope or transactions._scope is not scope
    ):
        raise TransactionScopeError("Model start requires its original admitted writer.")
    fixed = None
    try:
        admitted.require_unchanged(scope, admitted._initial)
        if type(command) is not FunctionToolModelStartCommand:
            raise ValueError("function_tool_model_start_command_invalid")
        original_command = command
        command = command.detached_for_apply()
        if command.history != admitted.observation.history:
            raise TransactionScopeError("Model start belongs to another admitted history.")
        fixed = MoveStartPhase(session, scope, admitted.observation, dialect)
        transactions._storage_phase = fixed
        _require_facts(admitted, command)
        fixed.require_admitted_checkpoint(admitted)
        # The same exact native participants already back model settlement.
        # Pin this start program too; a substituted fragment executes normally
        # but cannot preserve any prompt domain.
        preserved = ("catalog", "authorization") if (
            type(write_program) is ModelSettlementAdapter and write_program.dialect == dialect
            and write_program.matches(session)
            and command_implementations_current(_COMMAND_IMPLEMENTATIONS)
        ) else ()
        with prompt_domain_command(transactions, preserved=preserved):
            result = _write(fixed, command)
        session._require_read_participants()
        witness = fixed.witness()
        fixed.close()
        transactions._storage_phase = admitted
        admitted.require_scope(scope)
        # Only this complete, successful fixed command's final native witness is
        # acknowledged. Original admission remains immutable and generic exit
        # checks run afresh after control returns to the application.
        admitted._accepted = admitted, witness
        return replace(result, command=original_command)
    except BaseException:
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        transactions._storage_phase = admitted


def _require_facts(admitted, command):
    """Reuse only this writer's exact preparation; no second database read."""
    facts = getattr(admitted, "_model_start_facts", None)
    if type(facts) is not FunctionToolModelStartFacts or not _same_facts(
        facts, FunctionToolModelStartFacts(command.history, command.job, command.run,
            command.delegation, command.prefix, command.captured_policy, command.current_policy),
    ):
        raise TransactionScopeError("Model start differs from its original writer facts.")
    admitted._model_start_facts = None


def _write(phase, command):
    session, scope = phase.session, phase.scope
    events = MoveStartEvents(phase)
    runtime = RuntimeService(
        runtime=MoveStartRuntime(phase, run=command.run), events=events, transactions=session.transactions,
    )
    move = runtime.create_move_in_current_transaction(
        scope=scope, run_id=command.run.id, move_type=AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        payload=command.move_metadata, actor_id=command.actor_id,
    )
    if move.sequence != len(command.prefix) + 1:
        raise TransactionScopeError("Model start allocated a different ordinal.")
    move = runtime.transition_move_in_current_transaction(
        scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id=command.actor_id,
    )
    selection = events.append(event_type=SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE, actor_id=command.actor_id,
        source=AGENT_RUN_EVENT_SOURCE, payload=command.selection_payload(move.id))
    intent = events.append(event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
        actor_id=command.actor_id, source=AGENT_RUN_EVENT_SOURCE,
        payload=command.intent_payload(move.id, selection.id))
    started = events.append(event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=command.actor_id, source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=command.started_payload())
    return FunctionToolModelStartResult(command, move, selection, intent, started)


_COMMAND_IMPLEMENTATIONS = (capture_command_implementations(globals())
                            + capture_command_implementations(vars(_fragments)))
