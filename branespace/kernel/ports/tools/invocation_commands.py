"""Fixed invocation journal writes; no callback, permission or effect authority."""

from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.ports.tools.invocations import ToolInvocationRecord


def _json(value):
    return canonical_json_bytes(value).decode("utf-8")


def _record_json(record):
    if type(record) is not ToolInvocationRecord or type(record.move) is not Move:
        raise ValueError("tool_invocation_command_record_invalid")
    return _json(
        {
            "reservation": record.reservation.payload,
            "dispatch": record.dispatch,
            "settlement": record.settlement,
            "move": {
                "id": record.move.id,
                "run_id": record.move.run_id,
                "sequence": record.move.sequence,
                "move_type": record.move.move_type,
                "state": record.move.state.value,
                "payload": record.move.payload,
                "created_at": record.move.created_at,
                "updated_at": record.move.updated_at,
            },
            "reservation_event_id": record.reservation_event_id,
            "dispatch_event_id": record.dispatch_event_id,
            "settlement_event_id": record.settlement_event_id,
        }
    )


def invocation_command_record(encoded):
    """Decode owned scalar bytes without evaluating a caller's DTO graph."""
    if type(encoded) is not str:
        raise ValueError("tool_invocation_command_record_invalid")
    value = dict(parse_bounded_json(encoded, maximum_bytes=1_048_576))
    move = dict(value.pop("move"))
    move["state"] = MoveState(move["state"])
    value["reservation"] = ToolInvocationReservation(value["reservation"])
    return ToolInvocationRecord(**value, move=Move(**move))


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationReserveCommand:
    history: CoreHistoryAdmission
    operation_json: str
    expected_oauth_fences_json: str | None = None

    @classmethod
    def capture(cls, history, operation_fields, *, expected_oauth_fences=None):
        if "move_id" in operation_fields or "oauth_fences" in operation_fields:
            raise ValueError("tool_invocation_command_fields_invalid")
        return cls(
            history,
            _json(operation_fields),
            None if expected_oauth_fences is None else _json(expected_oauth_fences),
        )


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationDispatchCommand:
    history: CoreHistoryAdmission
    expected_json: str
    dispatched_at: str
    protected_resource_dispatch_json: str | None = None

    @classmethod
    def capture(cls, history, expected, *, dispatched_at, protected_resource_dispatch=None):
        return cls(
            history,
            _record_json(expected),
            dispatched_at,
            None if protected_resource_dispatch is None else _json(protected_resource_dispatch),
        )


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationSettleCommand:
    history: CoreHistoryAdmission
    expected_json: str
    observation_json: str
    response_admission_digest: str | None
    result_bytes: int
    settled_at: str

    @classmethod
    def capture(
        cls, history, expected, *, observation, response_admission_digest, result_bytes, settled_at
    ):
        return cls(
            history,
            _record_json(expected),
            _json(observation.payload),
            response_admission_digest,
            result_bytes,
            settled_at,
        )


ToolInvocationCommand = (
    ToolInvocationReserveCommand | ToolInvocationDispatchCommand | ToolInvocationSettleCommand
)
