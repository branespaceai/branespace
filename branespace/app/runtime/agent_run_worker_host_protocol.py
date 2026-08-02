"""Closed parent-side operation protocol for one sequential agent worker."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from branespace.app.runtime.agent_run_worker_protocol import (
    _AgentRunSequentialWorkerIdentity,
)
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
    _SEMANTIC_ENQUEUE_MAX_WAIT_NS,
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
    _AgentRunSequentialWorkerSemanticAffinity,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialCallbackError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    validate_computer_execution_response_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

__all__: tuple[str, ...] = ()


class _AgentRunSequentialWorkerDeferredComputerResult(Protocol):
    """Process-local custody whose JSON result exists only at delivery."""

    def materialize_for_callback_delivery(self) -> Mapping[str, Any]: ...


class _AgentRunSequentialWorkerCallbackDeliveryWindow(Protocol):
    """Shared cancellation linearizer held through one exact IPC enqueue."""

    def __enter__(self) -> bool: ...

    def __exit__(
        self,
        exception_type: Any,
        exception: Any,
        traceback: Any,
    ) -> bool | None: ...


class _AgentRunSequentialWorkerHostCallbacks(Protocol):
    def seal_base_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def seal_transient_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def recall_bound_memory(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]: ...

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any] | _AgentRunSequentialWorkerDeferredComputerResult: ...

    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> _AgentRunSequentialWorkerCallbackDeliveryWindow:
        """Confirm final DB currentness while holding cancellation exclusion."""
        ...


class _AgentRunSequentialWorkerOperationState:
    __slots__ = (
        "base_count",
        "computer_count",
        "memory_count",
        "memory_recalled",
        "transient_count",
    )

    def __init__(self) -> None:
        self.base_count: int | None = None
        self.computer_count = 0
        self.memory_count: int | None = None
        self.memory_recalled = False
        self.transient_count = 0


def _dispatch_host_operation(
    host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
    request: _AgentRunSequentialWorkerOperationRequest,
) -> _AgentRunSequentialWorkerOperationResult | _AgentRunSequentialWorkerDeferredComputerResult:
    if type(request) is not _AgentRunSequentialWorkerOperationRequest:
        raise ValueError("sequential agent worker operation is invalid.")
    if request.operation == "computer_execution":
        callback = getattr(host_callbacks, "execute_bound_computer", None)
        if not callable(callback):
            return _failed_operation_result(request, reason="unavailable")
        try:
            returned = callback(
                operation_ordinal=request.operation_ordinal,
                payload=request.payload,
            )
        except Exception:
            return _failed_operation_result(request, reason="unavailable")
        if type(returned) is _AgentRunSequentialWorkerOperationResult:
            raise ValueError("sequential agent worker computer callback bypassed custody.")
        if isinstance(returned, Mapping):
            compatible = to_json_compatible(returned)
            try:
                failure = AgentRunSequentialCallbackError(compatible).payload
            except TypeError, ValueError:
                raise ValueError(
                    "sequential agent worker computer callback result is invalid."
                ) from None
            if failure["role"] != "computer_execution":
                raise ValueError("sequential agent worker computer callback role drifted.")
            return _AgentRunSequentialWorkerOperationResult(
                operation=request.operation,
                operation_ordinal=request.operation_ordinal,
                state="failed",
                result=failure,
            )
        return returned
    callback_name = {
        "memory_recall": "recall_bound_memory",
        "model_inference": "invoke_bound_model_inference",
        "seal_base": "seal_base_blocks",
        "seal_transient": "seal_transient_blocks",
    }.get(request.operation)
    if callback_name is None:
        raise ValueError("sequential agent worker operation is invalid.")
    callback = getattr(host_callbacks, callback_name, None)
    if not callable(callback):
        return _failed_operation_result(request, reason="unavailable")
    try:
        returned = callback(
            operation_ordinal=request.operation_ordinal,
            payload=request.payload,
        )
        compatible = to_json_compatible(returned)
    except Exception:
        return _failed_operation_result(request, reason="unavailable")
    if type(compatible) is not dict:
        return _failed_operation_result(request, reason="response_invalid")
    state = (
        "failed"
        if compatible.get("schema_id") == "agent.run.sequential.callback_error.v1"
        else "succeeded"
    )
    try:
        return _AgentRunSequentialWorkerOperationResult(
            operation=request.operation,
            operation_ordinal=request.operation_ordinal,
            state=state,
            result=compatible,
        )
    except TypeError, ValueError:
        return _failed_operation_result(request, reason="response_invalid")


def _send_callback_result_in_delivery_window(
    *,
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
    request: _AgentRunSequentialWorkerOperationRequest,
    dispatched: (
        _AgentRunSequentialWorkerOperationResult | _AgentRunSequentialWorkerDeferredComputerResult
    ),
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
    send_operation_result: Callable[..., None],
) -> _AgentRunSequentialWorkerOperationResult:
    """Linearize final callback currentness with its exact IPC enqueue."""

    callback = getattr(host_callbacks, "callback_delivery_window", None)
    if not callable(callback):
        raise ValueError("sequential agent worker callback delivery is unavailable.")
    window = callback(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
    )
    enter = getattr(window, "__enter__", None)
    exit_window = getattr(window, "__exit__", None)
    if not callable(enter) or not callable(exit_window):
        raise ValueError("sequential agent worker callback delivery is unavailable.")
    with window as delivery_current:
        if type(delivery_current) is not bool or not delivery_current:
            raise ValueError("sequential agent worker callback delivery was revoked.")
        result = dispatched
        if (
            request.operation == "computer_execution"
            and type(result) is _AgentRunSequentialWorkerOperationResult
            and result.state != "failed"
        ):
            raise ValueError("sequential agent worker computer callback bypassed custody.")
        if type(result) is not _AgentRunSequentialWorkerOperationResult:
            if request.operation != "computer_execution":
                raise ValueError("sequential agent worker callback result is invalid.")
            result = _materialize_computer_result(dispatched, request=request)
            if result.state == "succeeded":
                result = _validate_and_record_operation_result(
                    request,
                    result,
                    semantic_input=semantic_input,
                    state=state,
                )
        send_operation_result(
            control,
            identity,
            affinity,
            result,
            deadline_monotonic_ns=(time.monotonic_ns() + _SEMANTIC_ENQUEUE_MAX_WAIT_NS),
        )
        return result


def _admit_operation_request(
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
) -> None:
    payload = to_json_compatible(request.payload)
    if type(payload) is not dict:
        raise ValueError("sequential agent worker operation payload is invalid.")
    if request.operation == "seal_base":
        if set(payload) != {"blocks", "handle_ordinals"} or state.base_count is not None:
            raise ValueError("sequential agent worker base sealing is invalid.")
        blocks = _text_blocks(payload["blocks"])
        if blocks != to_json_compatible(semantic_input.request["goal"]):
            raise ValueError("sequential agent worker base sealing drifted.")
        _require_ordinals(payload["handle_ordinals"], count=len(blocks), start=0)
        state.base_count = len(blocks)
        return
    if request.operation == "seal_transient":
        if set(payload) != {"blocks", "handle_ordinals"}:
            raise ValueError("sequential agent worker transient sealing is invalid.")
        blocks = _text_blocks(payload["blocks"])
        _require_ordinals(
            payload["handle_ordinals"],
            count=len(blocks),
            start=state.transient_count,
        )
        state.transient_count += len(blocks)
        return
    if request.operation == "memory_recall":
        if (
            payload
            or semantic_input.provider_context["memory_mode"] != "bound"
            or state.memory_recalled
        ):
            raise ValueError("sequential agent worker Memory recall is invalid.")
        state.memory_recalled = True
        return
    if request.operation == "model_inference":
        if set(payload) != {"generation", "layout"}:
            raise ValueError("sequential agent worker model callback is invalid.")
        _require_generation(payload["generation"])
        _require_layout(payload["layout"], state=state)
        return
    if request.operation == "computer_execution":
        if set(payload) != {"request"} or type(payload["request"]) is not dict:
            raise ValueError("sequential agent worker computer callback is invalid.")
        return
    raise ValueError("sequential agent worker operation is invalid.")


def _validate_and_record_operation_result(
    request: _AgentRunSequentialWorkerOperationRequest,
    result: _AgentRunSequentialWorkerOperationResult,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
) -> _AgentRunSequentialWorkerOperationResult:
    payload = to_json_compatible(result.result)
    try:
        if request.operation in ("seal_base", "seal_transient"):
            if payload:
                raise ValueError("sequential agent worker seal response is invalid.")
        elif request.operation == "memory_recall":
            state.memory_count = _memory_result_count(payload)
        elif request.operation == "model_inference":
            _require_model_result(payload)
        elif request.operation == "computer_execution":
            _require_computer_result(
                payload,
                semantic_input=semantic_input,
                expected_allowance_ordinal=state.computer_count + 1,
            )
            state.computer_count += 1
        else:
            raise ValueError("sequential agent worker operation response is invalid.")
    except TypeError, ValueError:
        return _failed_operation_result(request, reason="response_invalid")
    return result


def _materialize_computer_result(
    custody: _AgentRunSequentialWorkerDeferredComputerResult,
    *,
    request: _AgentRunSequentialWorkerOperationRequest,
) -> _AgentRunSequentialWorkerOperationResult:
    materialize = getattr(custody, "materialize_for_callback_delivery", None)
    if not callable(materialize):
        raise TypeError("computer result custody is invalid.")
    compatible = to_json_compatible(materialize())
    if type(compatible) is not dict:
        raise TypeError("computer result materialization is invalid.")
    state = (
        "failed"
        if compatible.get("schema_id") == "agent.run.sequential.callback_error.v1"
        else "succeeded"
    )
    return _AgentRunSequentialWorkerOperationResult(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
        state=state,
        result=compatible,
    )


def _text_blocks(
    value: Any,
    *,
    allow_empty_text: bool = False,
) -> list[dict[str, Any]]:
    if type(value) is not list or not value:
        raise ValueError("sequential agent worker text blocks are invalid.")
    for block in value:
        if (
            type(block) is not dict
            or set(block) != {"text", "type"}
            or block["type"] != "text"
            or type(block["text"]) is not str
            or (not allow_empty_text and not block["text"])
            or any(0xD800 <= ord(character) <= 0xDFFF for character in block["text"])
        ):
            raise ValueError("sequential agent worker text blocks are invalid.")
    return value


def _require_ordinals(value: Any, *, count: int, start: int) -> None:
    if type(value) is not list or value != list(range(start, start + count)):
        raise ValueError("sequential agent worker handle ordinals are invalid.")


def _require_generation(value: Any) -> None:
    if type(value) is not dict or set(value) not in (set(), {"max_output_tokens"}):
        raise ValueError("sequential agent worker model generation is invalid.")
    if value:
        maximum = value["max_output_tokens"]
        if type(maximum) is not int or not 1 <= maximum <= (1 << 63) - 1:
            raise ValueError("sequential agent worker model generation is invalid.")


def _require_layout(
    value: Any,
    *,
    state: _AgentRunSequentialWorkerOperationState,
) -> None:
    if type(value) is not list or not value:
        raise ValueError("sequential agent worker model layout is invalid.")
    seen: set[tuple[str, int]] = set()
    for entry in value:
        if type(entry) is not dict or set(entry) != {"kind", "handle_ordinal"}:
            raise ValueError("sequential agent worker model layout is invalid.")
        kind = entry["kind"]
        ordinal = entry["handle_ordinal"]
        limits = {
            "base": state.base_count,
            "memory": state.memory_count,
            "transient": state.transient_count,
        }
        limit = limits.get(kind)
        identity = (kind, ordinal)
        if (
            limit is None
            or type(ordinal) is not int
            or not 0 <= ordinal < limit
            or identity in seen
        ):
            raise ValueError("sequential agent worker model layout is invalid.")
        seen.add(identity)


def _memory_result_count(value: Any) -> int:
    if (
        type(value) is not dict
        or set(value) != {"items", "schema_id", "schema_version", "state"}
        or value["schema_id"] != "agent.run.sequential.memory_recall_size_shadow.v1"
        or value["schema_version"] != 1
        or value["state"] not in ("empty", "contributed")
        or type(value["items"]) is not list
    ):
        raise ValueError("sequential agent worker Memory result is invalid.")
    items = value["items"]
    if len(items) > 32 or (value["state"] == "empty") != (not items):
        raise ValueError("sequential agent worker Memory result is invalid.")
    aggregate_bytes = 0
    for ordinal, item in enumerate(items):
        text = item.get("text") if type(item) is dict else None
        if type(text) is str:
            aggregate_bytes += len(text.encode("utf-8"))
        if (
            type(item) is not dict
            or set(item) != {"handle_ordinal", "item_ordinal", "text"}
            or item["handle_ordinal"] != ordinal
            or item["item_ordinal"] != ordinal
            or type(text) is not str
            or not text
            or len(text) > 8_192
            or aggregate_bytes > 1_048_576
            or any(0xD800 <= ord(character) <= 0xDFFF for character in text)
        ):
            raise ValueError("sequential agent worker Memory result is invalid.")
    return len(items)


def _require_model_result(value: Any) -> None:
    if (
        type(value) is not dict
        or set(value) != {"output", "schema_id", "schema_version", "stop_reason"}
        or value["schema_id"] != "agent.run.sequential.model_callback_result.v1"
        or value["schema_version"] != 1
        or value["stop_reason"] not in (None, "complete", "max_output_tokens", "provider_stopped")
    ):
        raise ValueError("sequential agent worker model result is invalid.")
    _text_blocks(value["output"], allow_empty_text=True)


def _require_computer_result(
    value: Any,
    *,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    expected_allowance_ordinal: int,
) -> None:
    if (
        type(value) is not dict
        or set(value)
        != {
            "allowance_ordinal",
            "allowance_remaining",
            "delegation_state",
            "response",
            "schema_id",
            "schema_version",
        }
        or value["schema_id"] != "agent.run.sequential.computer_callback_result.v1"
        or value["schema_version"] != 1
    ):
        raise ValueError("sequential agent worker computer result is invalid.")
    ordinal = value["allowance_ordinal"]
    remaining = value["allowance_remaining"]
    delegation_state = value["delegation_state"]
    plan = semantic_input.provider_context["computer_plan"]
    allowance_total = plan["allowance_total"]
    if (
        type(ordinal) is not int
        or ordinal != expected_allowance_ordinal
        or type(remaining) is not int
        or remaining != allowance_total - ordinal
        or remaining < 0
        or delegation_state not in ("active", "exhausted", "expired")
        or (delegation_state == "exhausted") != (remaining == 0)
    ):
        raise ValueError("sequential agent worker computer allowance is invalid.")
    descriptor = plan["safe_resource_descriptor"]
    validate_computer_execution_response_payload(
        value["response"],
        contract_id=descriptor["contract_id"],
    )


def _failed_operation_result(
    request: _AgentRunSequentialWorkerOperationRequest,
    *,
    reason: str,
) -> _AgentRunSequentialWorkerOperationResult:
    role = {
        "computer_execution": "computer_execution",
        "memory_recall": "memory_recall",
        "model_inference": "model_inference",
        "seal_base": "model_inference",
        "seal_transient": "model_inference",
    }[request.operation]
    return _AgentRunSequentialWorkerOperationResult(
        operation=request.operation,
        operation_ordinal=request.operation_ordinal,
        state="failed",
        result={
            "schema_id": "agent.run.sequential.callback_error.v1",
            "schema_version": 1,
            "role": role,
            "reason": reason,
        },
    )
