"""Complete callback-free invocation writes inside the original admitted writer."""

from dataclasses import fields

from branespace.data_layer.transactions.phase import StorageObservationPhase, _ClosedCommandPhase
from branespace.kernel.domain.extensions.runtime import MoveState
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


def apply_invocation_command(store, command, *, scope, dialect):
    transactions = store._transactions
    admitted = transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase or scope is None
        or admitted.scope is not scope or transactions._scope is not scope
        or admitted.session.tool_invocations is not store
        or admitted.session.transactions is not transactions
        or admitted.session._connection is not store._connection
    ):
        raise TransactionScopeError("Invocation command requires its original admitted writer.")
    fixed = None
    try:
        admitted.finish()
        if type(command) not in (
            ToolInvocationReserveCommand, ToolInvocationDispatchCommand, ToolInvocationSettleCommand,
        ) or type(command.history) is not CoreHistoryAdmission:
            raise ValueError("tool_invocation_command_invalid")
        if command.history != admitted.observation.history:
            raise TransactionScopeError("Invocation command changed its admitted history.")
        # Closed execution accepts owned scalar values only, never mappings or
        # arbitrary objects with conversion/property callbacks.
        if any(type(getattr(command, field.name)) not in (str, int, type(None))
               for field in fields(command) if field.name != "history"):
            raise ValueError("tool_invocation_command_values_invalid")
        fixed = _ClosedCommandPhase(admitted.session, scope, admitted.observation, dialect)
        fixed._invocation_store = store
        fixed._event_appenders = (admitted.session.events, store._events, store._approvals._events)
        transactions._storage_phase = fixed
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


def invocation_fragment_owner(store, scope):
    """Only this complete command can replace a nested fragment savepoint."""
    phase = store._transactions._storage_phase
    if type(phase) is not _ClosedCommandPhase:
        return None
    root = getattr(phase, "_invocation_store", None)
    if root is None or (store is not root and store is not root._approvals):
        return None
    phase.require_scope(scope)
    if (phase.session.tool_invocations is not root
            or phase.session.transactions is not store._transactions
            or phase.session._connection is not store._connection):
        raise TransactionScopeError("Invocation fragment belongs to another command.")
    return phase


def _apply(phase, command):
    session, scope = phase.session, phase.scope
    store = session.tool_invocations
    runtime = RuntimeService(runtime=session.runtime, events=session.events,
                             transactions=session.transactions)
    if type(command) is ToolInvocationReserveCommand:
        value = dict(parse_bounded_json(command.operation_json, maximum_bytes=1_048_576))
        if "move_id" in value or "oauth_fences" in value:
            raise ValueError("tool_invocation_command_fields_invalid")
        approval = ToolOperationApproval(value["approved_record"])
        approval.transition("consumed", expected_revision=2, now=value["issued_at"])
        move = runtime.create_move_in_current_transaction(
            scope=scope, run_id=approval.payload["run_id"], move_type=TOOL_INVOCATION_MOVE_TYPE,
            payload=tool_invocation_move_metadata(invocation_id=value["invocation_id"], approval=approval),
            actor_id=approval.actor_id,
        )
        runtime.transition_move_in_current_transaction(
            scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id=approval.actor_id,
        )
        value["move_id"] = move.id
        fences = None
        if approval.payload["authentication_class"] == "oauth_bearer":
            fences = store.prepare_oauth_fences(scope=scope, operation_fields=value)
            if (command.expected_oauth_fences_json is not None and fences !=
                    parse_bounded_json(command.expected_oauth_fences_json, maximum_bytes=32_768)):
                raise ValueError("tool_oauth_fence_invalid")
        elif command.expected_oauth_fences_json is not None:
            raise ValueError("tool_oauth_fence_invalid")
        value["oauth_fences"] = fences if fences is not None else dict.fromkeys((
            "credential_revision", "access_token_release_seal_digest", "credential_use_fence_digest",
        ))
        return store.create_reserved(scope=scope, reservation=ToolInvocationReservation(value))
    expected = invocation_command_record(command.expected_json)
    if type(command) is ToolInvocationDispatchCommand:
        protected = (None if command.protected_resource_dispatch_json is None else
                     parse_bounded_json(command.protected_resource_dispatch_json, maximum_bytes=32_768))
        return store.mark_dispatch_started(
            scope=scope, expected=expected, dispatched_at=command.dispatched_at,
            protected_resource_dispatch=protected,
        )
    runtime.transition_move_in_current_transaction(
        scope=scope, move_id=expected.move.id, state=MoveState.COMPLETED,
        actor_id=expected.reservation.approval.actor_id,
    )
    return store.record_settlement(
        scope=scope, expected=expected,
        observation=ToolObservation(parse_bounded_json(command.observation_json, maximum_bytes=32_768)),
        response_admission_digest=command.response_admission_digest,
        result_bytes=command.result_bytes, settled_at=command.settled_at,
    )
