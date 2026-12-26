"""Validate a tool Move and settled invocation history in the caller's existing snapshot."""

from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_MOVE_TYPE,
    RunToolLimits,
    tool_invocation_move_metadata,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_RESULT_BYTES,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError


def require_new_move_prefix(reservation, approved, moves) -> None:
    if (
        len(moves) < 2
        or moves[-1].id != reservation.payload["move_id"]
        or moves[-2].id != approved.payload["source_model_move_id"]
        or any(move.sequence != index for index, move in enumerate(moves, 1))
        or any(move.state is not MoveState.COMPLETED for move in moves[:-1])
        or moves[-1].payload
        != tool_invocation_move_metadata(
            invocation_id=reservation.payload["invocation_id"], approval=approved
        )
        or moves[-1].move_type != TOOL_INVOCATION_MOVE_TYPE
    ):
        raise ToolInvocationPersistenceError("tool_invocation_prefix_invalid")


def checked_run_limits(limits, argument_bytes, result_limit_bytes):
    if (
        type(limits) is not RunToolLimits
        or type(argument_bytes) is not int
        or not 2 <= argument_bytes <= MAX_ARGUMENT_BYTES
        or type(result_limit_bytes) is not int
        or not 1 <= result_limit_bytes <= MAX_RESULT_BYTES
    ):
        raise ToolInvocationPersistenceError("tool_run_budget_binding_changed")
    return limits.payload
