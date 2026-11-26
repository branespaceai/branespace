"""One-use computer response custody after durable T2 settlement."""

from __future__ import annotations

from collections.abc import Mapping
from threading import get_ident
from typing import Any, NoReturn

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
    SequentialRunComputerOperationState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import ComputerExecutionResponse
from branespace.kernel.domain.substrate.json_values import freeze_json_like

from .contracts import (
    SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES,
    SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID,
    SequentialComputerCallbackPersistence,
)


class SequentialComputerDeferredResult:
    """One-use response custody materialized only under delivery currentness."""

    __slots__ = (
        "_delegation",
        "_operation",
        "_owner_thread_id",
        "_persistence",
        "_response",
        "_used",
        "_delivery_observer",
    )

    def __init__(
        self,
        *,
        persistence: SequentialComputerCallbackPersistence,
        delegation: SequentialRunDelegation,
        operation: SequentialRunComputerOperationRecord,
        response: ComputerExecutionResponse,
    ) -> None:
        if (
            type(persistence) is not SequentialComputerCallbackPersistence
            or type(delegation) is not SequentialRunDelegation
            or type(operation) is not SequentialRunComputerOperationRecord
            or operation.state is not SequentialRunComputerOperationState.TERMINAL_RECORDED
            or type(response) is not ComputerExecutionResponse
            or operation.provider_outcome != response.outcome
            or operation.payload["delegation_id"] != delegation.delegation_id
            or operation.payload["delegation_scope_digest"] != delegation.delegation_scope_digest
        ):
            raise TypeError("sequential computer delivery custody is invalid.")
        self._persistence = persistence
        self._delegation = delegation
        self._operation = operation
        self._response = response
        self._owner_thread_id = get_ident()
        self._used = False
        self._delivery_observer = None

    def observe_delivery(self, observer):
        if self._used or self._delivery_observer is not None or not callable(observer):
            raise RuntimeError("Computer delivery observer is unavailable.")
        self._delivery_observer = observer

    def materialize_for_callback_delivery(self) -> Mapping[str, Any]:
        """Strictly reread T2 facts and create the sole worker-visible copy."""

        if get_ident() != self._owner_thread_id or self._used:
            raise RuntimeError("sequential computer result custody is unavailable.")
        self._used = True
        with self._persistence.read("computer_callback_delivery") as persistence:
            value = self._read_delivery(persistence)
        if self._delivery_observer is not None:
            self._delivery_observer(value)
            self._delivery_observer = None
        return value

    def _read_delivery(self, persistence):
        operation = persistence.operations.get_operation(self._operation.operation_id)
        delegation = persistence.delegations.get(self._delegation.delegation_id)
        if operation != self._operation or delegation != self._delegation:
            raise RuntimeError("sequential computer result currentness is unavailable.")
        allowance_ordinal = operation.payload["allowance_ordinal"]
        allowance_total = delegation.scope.allowance_total
        allowance_remaining = allowance_total - allowance_ordinal
        if (
            delegation.active_operation_id is not None
            or delegation.allowance_reserved != allowance_ordinal
            or delegation.next_allowance_ordinal != allowance_ordinal + 1
            or allowance_remaining < 0
            or delegation.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
            or (delegation.state is SequentialRunDelegationState.EXHAUSTED)
            != (allowance_remaining == 0)
        ):
            raise RuntimeError("sequential computer delivery allowance is invalid.")
        value = freeze_json_like(
            {
                "schema_id": SEQUENTIAL_COMPUTER_CALLBACK_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "allowance_ordinal": allowance_ordinal,
                "allowance_remaining": allowance_remaining,
                "delegation_state": delegation.state.value,
                "response": self._response.payload,
            }
        )
        if len(canonical_json_bytes(value)) > (
            SEQUENTIAL_COMPUTER_CALLBACK_RESULT_MAX_CANONICAL_BYTES
        ):
            raise RuntimeError("sequential computer callback result exceeds its limit.")
        return value

    def __repr__(self) -> str:
        return "<SequentialComputerDeferredResult redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential computer delivery custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("sequential computer delivery custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential computer delivery custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential computer delivery custody is nonserializable.")
