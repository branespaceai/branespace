"""Exact selected-v2 local.cli terminal result contract."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
)

_RESULT_GUARD = object()
_UNAVAILABLE = "selected v2 local.cli sequential production execution is unavailable."


class LocalCliSequentialResponseConstructionProductionExecutionResult:
    """Exact content-free v2 result or one local.cli construction operation."""

    __slots__ = ("_claim_seal", "_command_result", "_operation", "state")

    def __init__(
        self,
        *,
        _guard: object,
        state: str,
        command_result: AgentRunSequentialResponseConstructionCommandResult | None,
        operation: _PreparedSequentialResponseConstructionOperation | None,
    ) -> None:
        valid_projection = (
            state == "projected"
            and type(command_result) is AgentRunSequentialResponseConstructionCommandResult
            and command_result.disclosure is None
            and operation is None
        )
        valid_operation = (
            state == "construction_ready"
            and command_result is None
            and type(operation) is _PreparedSequentialResponseConstructionOperation
        )
        if _guard is not _RESULT_GUARD or not (valid_projection or valid_operation):
            del _guard, command_result, operation
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "_command_result", command_result)
        object.__setattr__(self, "_operation", operation)
        object.__setattr__(self, "_claim_seal", object())

    @property
    def command_result(self) -> AgentRunSequentialResponseConstructionCommandResult | None:
        return self._command_result

    @property
    def operation(self) -> _PreparedSequentialResponseConstructionOperation | None:
        return self._operation

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return f"<selected v2 local.cli production execution state={self.state!r}>"


def _mint_local_cli_response_construction_result(
    *,
    state: str,
    command_result: AgentRunSequentialResponseConstructionCommandResult | None,
    operation: _PreparedSequentialResponseConstructionOperation | None,
) -> LocalCliSequentialResponseConstructionProductionExecutionResult:
    return LocalCliSequentialResponseConstructionProductionExecutionResult(
        _guard=_RESULT_GUARD,
        state=state,
        command_result=command_result,
        operation=operation,
    )


def _projected_local_cli_response_construction_result(
    command_result: AgentRunSequentialResponseConstructionCommandResult,
) -> LocalCliSequentialResponseConstructionProductionExecutionResult:
    return _mint_local_cli_response_construction_result(
        state="projected",
        command_result=command_result,
        operation=None,
    )


def _construction_ready_local_cli_response_construction_result(
    operation: _PreparedSequentialResponseConstructionOperation,
) -> LocalCliSequentialResponseConstructionProductionExecutionResult:
    return _mint_local_cli_response_construction_result(
        state="construction_ready",
        command_result=None,
        operation=operation,
    )


__all__: tuple[str, ...] = ()
