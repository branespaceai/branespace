"""Host callbacks and semantic input for sequential worker protocol tests."""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.computer.resources.descriptors import _descriptor

RUN_ID = "00000000-0000-4000-8000-000000000021"


SESSION_ID = "00000000-0000-4000-8000-000000000022"


BINDING_DIGEST = "sha256:" + "3" * 64


class RecordingHostCallbacks:
    def __init__(
        self,
        *,
        memory_items: tuple[str, ...] = (),
        callback_seen: threading.Event | None = None,
        computer_result: Any = None,
    ) -> None:
        self.operations: list[tuple[str, int, dict[str, Any]]] = []
        self.memory_items = memory_items
        self.callback_seen = callback_seen
        self.model_count = 0
        self.delivery_windows: list[tuple[str, int]] = []
        self.computer_result = (
            _computer_callback_result() if computer_result is None else computer_result
        )
        self.computer_materializations = 0

    def seal_base_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("seal_base", operation_ordinal, payload)
        if self.callback_seen is not None:
            self.callback_seen.set()
        return {}

    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("emit_activity", operation_ordinal, payload)
        return {}

    def seal_transient_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("seal_transient", operation_ordinal, payload)
        return {}

    def recall_bound_memory(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("memory_recall", operation_ordinal, payload)
        return {
            "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
            "schema_version": 1,
            "state": "contributed" if self.memory_items else "empty",
            "items": [
                {
                    "item_ordinal": ordinal,
                    "text": text,
                    "handle_ordinal": ordinal,
                }
                for ordinal, text in enumerate(self.memory_items)
            ],
        }

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("model_inference", operation_ordinal, payload)
        self.model_count += 1
        return {
            "schema_id": "agent.run.sequential.model_callback_result.v1",
            "schema_version": 1,
            "output": [{"type": "text", "text": f"model result {self.model_count}"}],
            "stop_reason": None,
        }

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> DeferredComputerResult:
        self._record("computer_execution", operation_ordinal, payload)
        return DeferredComputerResult(self)

    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        self.delivery_windows.append((operation, operation_ordinal))
        yield True

    def _record(
        self,
        name: str,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> None:
        compatible = to_json_compatible(payload)
        assert type(compatible) is dict
        self.operations.append((name, operation_ordinal, compatible))


class FailingModelHostCallbacks(RecordingHostCallbacks):
    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("model_inference", operation_ordinal, payload)
        return {
            "schema_id": "agent.run.sequential.callback_error.v1",
            "schema_version": 1,
            "role": "model_inference",
            "reason": "provider_failed",
        }


class UnavailableActivityHostCallbacks(RecordingHostCallbacks):
    emit_activity = None


class FailingActivityHostCallbacks(RecordingHostCallbacks):
    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("emit_activity", operation_ordinal, payload)
        raise RuntimeError("presentation sink unavailable")


class DeferredComputerResult:
    def __init__(self, owner: RecordingHostCallbacks) -> None:
        self._owner = owner

    def materialize_for_callback_delivery(self) -> Any:
        self._owner.computer_materializations += 1
        return self._owner.computer_result


class RevokedComputerHostCallbacks(RecordingHostCallbacks):
    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        self.delivery_windows.append((operation, operation_ordinal))
        yield operation != "computer_execution"


class LinearizedModelHostCallbacks(RecordingHostCallbacks):
    def __init__(self, *, block_model_return: bool = False) -> None:
        super().__init__()
        self._delivery_lock = threading.Lock()
        self._block_model_return = block_model_return
        self._cancelled = False
        self.model_effect_known = threading.Event()
        self.allow_model_return = threading.Event()
        self.cancel_attempted = threading.Event()
        self.cancel_complete = threading.Event()

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        result = super().invoke_bound_model_inference(
            operation_ordinal=operation_ordinal,
            payload=payload,
        )
        self.model_effect_known.set()
        if self._block_model_return and not self.allow_model_return.wait(5.0):
            raise RuntimeError("fixture model callback was not released.")
        return result

    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        with self._delivery_lock:
            self.delivery_windows.append((operation, operation_ordinal))
            yield not self._cancelled

    def cancel(self) -> None:
        self.cancel_attempted.set()
        with self._delivery_lock:
            self._cancelled = True
        self.cancel_complete.set()


def _computer_callback_result() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.computer_callback_result.v1",
        "schema_version": 1,
        "allowance_ordinal": 1,
        "allowance_remaining": 0,
        "delegation_state": "exhausted",
        "response": {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": {
                "data_base64": "aGVsbG8=",
                "byte_count": 5,
                "complete": True,
            },
            "stderr": {
                "data_base64": "",
                "byte_count": 0,
                "complete": True,
            },
        },
    }


def _semantic_input(*, memory_mode: str = "disabled") -> AgentRunSequentialWorkerSemanticInput:
    return AgentRunSequentialWorkerSemanticInput(
        request={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "goal"}],
        },
        provider_context={
            "schema_id": "agent.run.sequential.provider_context.v1",
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": BINDING_DIGEST,
            "memory_mode": memory_mode,
            "plugin_settings": {
                "schema_id": "agent.run.sequential.worker_settings.v1",
                "schema_version": 1,
                "plugin_id": "ai.example.sequential_worker",
                "plugin_version": "1.0.0",
                "manifest_digest": "sha256:" + "a" * 64,
                "revision": None,
                "settings": {},
            },
            "computer_plan": {
                "schema_id": "agent.run.sequential.computer_plan.v1",
                "schema_version": 1,
                "role_alias": "computer",
                "safe_resource_descriptor": _descriptor().payload,
                "approved_cwd": "/tmp",
                "approved_predicates": [
                    {
                        "schema_id": "computer.execute.predicate.run_delegated.v1",
                        "schema_version": 1,
                        "predicate_ordinal": 1,
                        "approval_requirement": "run_delegated",
                        "predicate_kind": "exact_executable",
                        "executable": "/bin/printf",
                    }
                ],
                "allowance_total": 1,
                "delegation_expires_at": "2026-08-01T12:10:00Z",
                "principal_class": "current_user",
                "computer_output_flow_id": (
                    "computer.output_to_agent_bound_model_and_local_operator.v1"
                ),
                "mediated_callbacks_only": True,
                "agent_worker_containment": "none",
            },
        },
        run_id=RUN_ID,
        session_id=SESSION_ID,
    )
