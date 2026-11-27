"""Complete callback-free invocation writes inside the original admitted writer."""

from dataclasses import fields
from importlib import import_module
from sys import modules

from branespace.data_layer.common.agent_custody.tool_invocations.readback import _native_readers
from branespace.data_layer.common.agent_custody.tool_invocations.reservation import (
    original_reservation_command,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    FixedPromptObservation,
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.observations import (
    fixed_writer_reads_excluded,
    native_readers_match,
    prompt_domain_command,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_MOVE_TYPE,
    ToolInvocationReservation,
    tool_invocation_move_metadata,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.invocation_commands import (
    ToolInvocationDispatchCommand,
    ToolInvocationReserveCommand,
    ToolInvocationSettleCommand,
    invocation_command_record,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService


def apply_invocation_command(store, command, *, scope, dialect, implementations):
    transactions = store._transactions
    admitted = transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase
        or scope is None
        or admitted.scope is not scope
        or transactions._scope is not scope
        or admitted.session.tool_invocations is not store
        or admitted.session.transactions is not transactions
        or admitted.session._connection is not store._connection
    ):
        raise TransactionScopeError("Invocation command requires its original admitted writer.")
    fixed = None
    try:
        admitted.finish()
        if (
            type(command)
            not in (
                ToolInvocationReserveCommand,
                ToolInvocationDispatchCommand,
                ToolInvocationSettleCommand,
            )
            or type(command.history) is not CoreHistoryAdmission
        ):
            raise ValueError("tool_invocation_command_invalid")
        if command.history != admitted.observation.history:
            raise TransactionScopeError("Invocation command changed its admitted history.")
        # Closed execution accepts owned scalar values only, never mappings or
        # arbitrary objects with conversion/property callbacks.
        if any(
            type(getattr(command, field.name)) not in (str, int, type(None))
            for field in fields(command)
            if field.name != "history"
        ):
            raise ValueError("tool_invocation_command_values_invalid")
        preserved = _preserved_domains(store, admitted.session, dialect, implementations)
        fixed = _ClosedCommandPhase(
            admitted.session, scope, admitted.observation, dialect, parent=admitted
        )
        fixed._invocation_store = store
        fixed._native_invocation_command = bool(preserved)
        captured = getattr(admitted, "_invocation_move_inputs", None)
        use_moves = (
            preserved
            and type(command) in (ToolInvocationReserveCommand, ToolInvocationSettleCommand)
            and captured is not None
            and fixed_writer_reads_excluded(admitted.session)
            and admitted.read_checkpoint(scope) == captured[0]
        )
        fixed._event_appenders = (admitted.session.events, store._events, store._approvals._events)
        loan = FixedPromptObservation(
            admitted,
            fixed,
            domains=preserved,
            program=lambda: (
                _preserved_domains(store, admitted.session, dialect, implementations) == preserved
                and command_implementations_current(_COMMAND_IMPLEMENTATIONS, participants=(fixed,))
            ),
        )
        fixed._invocation_observations = loan
        transactions._storage_phase = fixed
        if use_moves:
            fixed._move_inputs = fixed.witness(), captured[1:]
        # The captured command changes invocation custody, its Move and the
        # operation approval only. Current grants and OAuth/source lineage are
        # checked outside this callback-free write set and remain unchanged.
        with prompt_domain_command(transactions, preserved=preserved), loan.activate():
            result = _apply(fixed, command)
        admitted.session._require_read_participants()
        witness = fixed.witness()
        fixed.close()
        transactions._storage_phase = admitted

        admitted.require_scope(scope)
        admitted._accepted = admitted, witness
        return result
    except BaseException:
        # A caller cannot catch a partially applied command and commit its prefix.
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        transactions._storage_phase = admitted


def _preserved_domains(store, session, dialect, implementations):
    # Reuse requires the same native program, not just the same object identity.
    # Ordinary command execution remains available to substituted test/adapters.
    if not _native_readers(store, implementations) or not original_reservation_command():
        return ()
    event_pin, runtime_pin = implementations[8], implementations[5]
    participants = (session.runtime, session.events, store._events, store._approvals._events)
    if not native_readers_match(
        participants, (runtime_pin, event_pin, event_pin, event_pin), store._connection
    ):
        return ()
    path = (
        "sqlite.governance.authorizations.resource_use"
        if dialect == "sqlite"
        else dialect + ".tools.authorization_resources"
    )
    helpers = import_module(f"branespace.data_layer.{path}")
    dependencies = getattr(helpers, "_INVOCATION_COMMAND_IMPLEMENTATIONS", ())
    native = modules[type(store).__module__]
    events = modules[type(store._events).__module__]
    native_program = getattr(native, "_INVOCATION_NATIVE_IMPLEMENTATIONS", ())
    event_program = getattr(events, "_EVENT_COMMAND_IMPLEMENTATIONS", ())
    if (
        not dependencies
        or not command_implementations_current(_COMMAND_IMPLEMENTATIONS)
        or not native_program
        or not command_implementations_current(native_program)
        or not event_program
        or not command_implementations_current(event_program)
        or not command_implementations_current(dependencies, participants=participants)
    ):
        return ()
    return "catalog", "authorization"


def invocation_fragment_owner(store, scope):
    """Only this complete command can replace a nested fragment savepoint."""
    phase = store._transactions._storage_phase
    if type(phase) is not _ClosedCommandPhase:
        return None
    root = getattr(phase, "_invocation_store", None)
    if root is None or (store is not root and store is not root._approvals):
        return None
    phase.require_scope(scope)
    if (
        phase.session.tool_invocations is not root
        or phase.session.transactions is not store._transactions
        or phase.session._connection is not store._connection
    ):
        raise TransactionScopeError("Invocation fragment belongs to another command.")
    return phase


def _command_move(phase, approval, metadata, *, current=None):
    """The selected runtime writes the Move and its ordered events as one command."""
    from branespace.data_layer.common.agent_custody.terminal import sequence_move
    from branespace.data_layer.common.agent_custody.terminal.lifecycle import _runtime_writer
    from branespace.data_layer.common.transactions.canonical_commands import (
        _INITIAL_COMMAND_PROGRAM,
    )

    if not phase._native_invocation_command:
        return NotImplemented
    session = phase.session
    writer = _runtime_writer(session.runtime_commands, phase.scope, _INITIAL_COMMAND_PROGRAM)
    if writer is None:
        return NotImplemented
    value = approval.payload
    # A reservation is legal only immediately after its completed model Move.
    # The storage command also checks the tail when it inserts the new Move.
    previous = value["source_model_move_id"] if current is None else current.id
    saved = getattr(phase, "_move_inputs", None)
    phase._move_inputs = None
    inputs = saved[1] if saved is not None and saved[0] == phase.witness() else None
    if inputs is not None and (inputs[0].job_id, inputs[0].run_id) == (
        value["job_id"],
        value["run_id"],
    ):
        from branespace.data_layer.common.agent_custody.currentness.parents import decode_parents

        # Both closed commands consume this prefix before their very first write.
        # The decoder is the same native Job/Run/Move reader used by the graph.
        moves = decode_parents(inputs[2], inputs[0], dialect=phase._dialect, include_moves=False)[3]
        prefix = *inputs[1], moves
    else:
        prefix = session.runtime.get_job_run_moves(
            value["job_id"], value["run_id"], prefix_limit=65
        )
    if prefix is NotImplemented:
        return NotImplemented
    job, run, moves = prefix
    if (
        job is None
        or job.state is not JobState.RUNNING
        or run is None
        or run.state is not RunState.RUNNING
        or run.job_id != job.id
        or not 0 < len(moves) < 65
        or moves[-1].id != previous
    ):
        return NotImplemented
    move = moves[-1]
    if current is None:
        if (
            move.state is not MoveState.COMPLETED
            or move.move_type != "agent.run.model_inference.v1"
        ):
            return NotImplemented
        ordinal, target = move.sequence + 1, MoveState.RUNNING
    else:
        if move != current:
            return NotImplemented
        ordinal, target = current.sequence, MoveState.COMPLETED
    result = sequence_move.write_move(
        writer,
        run=run,
        ordinal=ordinal,
        move_type=TOOL_INVOCATION_MOVE_TYPE,
        payload=metadata,
        actor_id=approval.actor_id,
        target=target,
        current=current,
    )
    if current is None and result is not NotImplemented and fixed_writer_reads_excluded(session):
        # The native command verified the newly inserted Move and its events.
        # It only appends one Move to the prefix read under this same writer.
        phase._reserved_move_prefix = (phase.witness(), job, run, (*moves, result))
    return result


def reserved_move_prefix(store, run_id, job_id, move_id):
    phase = store._transactions._storage_phase
    if (
        type(phase) is not _ClosedCommandPhase
        or phase.session.tool_invocations is not store
        or getattr(phase, "_invocation_store", None) is not store
    ):
        return None
    entry = getattr(phase, "_reserved_move_prefix", None)
    if entry is None:
        return None
    witness, job, run, moves = entry
    if (job.id, run.id, moves[-1].id) != (job_id, run_id, move_id):
        return None
    if not fixed_writer_reads_excluded(phase.session) or phase.witness() != witness:
        phase._reserved_move_prefix = None
        return None
    return moves, run, job


def confirmed_reservation_prefix(store, reservation):
    approval = reservation.approval
    value = approval.payload
    parents = reserved_move_prefix(
        store, value["run_id"], value["job_id"], reservation.payload["move_id"]
    )
    if parents is None:
        return False
    moves, _, _ = parents
    # Missing or contradictory facts take the original validators, including
    # their exact refusal order. Never repair a prefix based on a local ID.
    return (
        len(moves) >= 2
        and moves[-2].id == value["source_model_move_id"]
        and moves[-2].move_type == "agent.run.model_inference.v1"
        and moves[-1].state is MoveState.RUNNING
        and moves[-1].move_type == TOOL_INVOCATION_MOVE_TYPE
        and moves[-1].payload
        == tool_invocation_move_metadata(
            invocation_id=reservation.payload["invocation_id"], approval=approval
        )
        and all(move.sequence == index for index, move in enumerate(moves, 1))
        and all(move.state is MoveState.COMPLETED for move in moves[:-1])
    )


def _apply(phase, command):
    session, scope = phase.session, phase.scope
    store = session.tool_invocations
    runtime = RuntimeService(
        runtime=session.runtime, events=session.events, transactions=session.transactions
    )
    if type(command) is ToolInvocationReserveCommand:
        value = dict(parse_bounded_json(command.operation_json, maximum_bytes=1_048_576))
        if "move_id" in value or "oauth_fences" in value:
            raise ValueError("tool_invocation_command_fields_invalid")
        approval = ToolOperationApproval(value["approved_record"])
        approval.transition("consumed", expected_revision=2, now=value["issued_at"])
        metadata = tool_invocation_move_metadata(
            invocation_id=value["invocation_id"], approval=approval
        )
        with phase._invocation_observations.owned_fragment():
            move = _command_move(phase, approval, metadata)
            if move is NotImplemented:
                move = runtime.create_move_in_current_transaction(
                    scope=scope,
                    run_id=approval.payload["run_id"],
                    move_type=TOOL_INVOCATION_MOVE_TYPE,
                    payload=metadata,
                    actor_id=approval.actor_id,
                )
                runtime.transition_move_in_current_transaction(
                    scope=scope,
                    move_id=move.id,
                    state=MoveState.RUNNING,
                    actor_id=approval.actor_id,
                )
        value["move_id"] = move.id
        fences = None
        if approval.payload["authentication_class"] == "oauth_bearer":
            fences = store.prepare_oauth_fences(scope=scope, operation_fields=value)
            if command.expected_oauth_fences_json is not None and fences != parse_bounded_json(
                command.expected_oauth_fences_json, maximum_bytes=32_768
            ):
                raise ValueError("tool_oauth_fence_invalid")
        elif command.expected_oauth_fences_json is not None:
            raise ValueError("tool_oauth_fence_invalid")
        value["oauth_fences"] = (
            fences
            if fences is not None
            else dict.fromkeys(
                (
                    "credential_revision",
                    "access_token_release_seal_digest",
                    "credential_use_fence_digest",
                )
            )
        )
        return store.create_reserved(scope=scope, reservation=ToolInvocationReservation(value))
    expected = invocation_command_record(command.expected_json)
    if type(command) is ToolInvocationDispatchCommand:
        protected = (
            None
            if command.protected_resource_dispatch_json is None
            else parse_bounded_json(command.protected_resource_dispatch_json, maximum_bytes=32_768)
        )
        return store.mark_dispatch_started(
            scope=scope,
            expected=expected,
            dispatched_at=command.dispatched_at,
            protected_resource_dispatch=protected,
        )
    with phase._invocation_observations.owned_fragment():
        settled_move = _command_move(
            phase, expected.reservation.approval, expected.move.payload, current=expected.move
        )
        if settled_move is NotImplemented:
            runtime.transition_move_in_current_transaction(
                scope=scope,
                move_id=expected.move.id,
                state=MoveState.COMPLETED,
                actor_id=expected.reservation.approval.actor_id,
            )
    return store.record_settlement(
        scope=scope,
        expected=expected,
        observation=ToolObservation(
            parse_bounded_json(command.observation_json, maximum_bytes=32_768)
        ),
        response_admission_digest=command.response_admission_digest,
        result_bytes=command.result_bytes,
        settled_at=command.settled_at,
    )


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())
