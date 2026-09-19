"""Recording model, memory, native-tool and lifecycle doubles for worker-host tests."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from branespace.app.runtime.agent_worker.evidence import (
    _AgentRunSequentialWorkerTerminationEvidence,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialNativeToolCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleSnapshot,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallItem,
    SequentialMemoryRecallResult,
)
from branespace.kernel.domain.extensions.runtime import (
    Move,
    MoveState,
)

_RUN_ID = "11111111-1111-4111-8111-111111111111"


class _FakeSessionPredicate:
    def __init__(self) -> None:
        self.current = True
        self.frozen = False
        self.frame_checks: list[tuple[SequentialMoveRole, int]] = []

    def frame_delivery_is_current(
        self,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> bool:
        self.frame_checks.append((role, callback_ordinal))
        return self.current and not self.frozen

    def freeze(self) -> None:
        self.frozen = True


class _FakeLifecycle:
    def __init__(self) -> None:
        self.revoke_count = 0
        self.freeze_count = 0
        self.snapshot = SequentialMoveLifecycleSnapshot(
            callback_attempt_count=0,
            callback_return_count=0,
            records=(),
            poisoned=False,
            outcome_unknown=False,
            cancellation_revoked=False,
        )

    def revoke_for_cancellation(self) -> None:
        self.revoke_count += 1

    def freeze(self) -> SequentialMoveLifecycleSnapshot:
        self.freeze_count += 1
        return self.snapshot


class _FakeModelCallback:
    def __init__(self, *, next_sequence: int) -> None:
        self.layouts: list[SequentialAgentResolvedModelLayout] = []
        self.generations: list[dict[str, Any]] = []
        self.failure_reason: str | None = None
        self.frozen = False
        self.next_sequence = next_sequence
        self.terminal_move: Move | None = None

    def invoke(
        self,
        *,
        layout: SequentialAgentResolvedModelLayout,
        generation: dict[str, Any],
    ) -> dict[str, Any]:
        move_state = MoveState.FAILED if self.failure_reason is not None else MoveState.COMPLETED
        self.terminal_move = Move(
            id=f"77777777-7777-4777-8777-{self.next_sequence:012d}",
            run_id=_RUN_ID,
            sequence=self.next_sequence,
            move_type="agent.run.model_inference.v1",
            state=move_state,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )
        self.next_sequence += 1
        if self.failure_reason is not None:
            raise SequentialAgentModelCallbackUnavailable(self.failure_reason)
        self.layouts.append(layout)
        self.generations.append(generation)
        return {
            "schema_id": "agent.run.sequential.model_callback_result.v1",
            "schema_version": 1,
            "output": [
                {
                    "type": "text",
                    "text": f"model output {len(self.layouts)}",
                }
            ],
            "stop_reason": None,
        }

    def freeze(self) -> None:
        self.frozen = True


class _FakeMemoryCallback:
    def __init__(self) -> None:
        self.completed_move = Move(
            id="66666666-6666-4666-8666-666666666666",
            run_id=_RUN_ID,
            sequence=1,
            move_type="agent.run.memory_recall.v1",
            state=MoveState.COMPLETED,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )
        self.recall_count = 0
        self.revoke_count = 0
        self.terminal_move = self.completed_move

    def recall(self) -> SequentialMemoryRecallResult:
        self.recall_count += 1
        return SequentialMemoryRecallResult(
            state="contributed",
            items=(SequentialMemoryRecallItem(item_ordinal=0, text="recalled text"),),
        )

    def retire_for_host_freeze(self) -> None:
        self.revoke_count += 1


class _FakeComputerCallback:
    def __init__(self) -> None:
        self.frozen = False

    def freeze(self) -> None:
        self.frozen = True


class _FakeNativeToolCallback:
    def __init__(self, *, role: SequentialMoveRole, next_sequence: int) -> None:
        self.role = role
        self.next_sequence = next_sequence
        self.calls: list[dict[str, str]] = []
        self.failure_reason: str | None = None
        self.raise_unexpected = False
        self.frozen = False
        self.terminal_move: Move | None = None
        self.result: dict[str, Any] = (
            {
                "schema_id": "agent.run.sequential.image_generation_result.v1",
                "schema_version": 1,
                "artifact": {
                    "display_name": "generated.png",
                    "media_type": "image/png",
                    "size_bytes": 8,
                    "sha256": "sha256:" + ("a" * 64),
                },
            }
            if role is SequentialMoveRole.IMAGE_GENERATION
            else {
                "schema_id": "agent.run.sequential.web_search_result.v1",
                "schema_version": 1,
                "answer": "Search answer.",
                "sources": [
                    {
                        "source_ordinal": 1,
                        "title": "Primary source",
                        "url": "https://example.com/",
                    }
                ],
            }
        )

    def invoke(self, **payload: str) -> Mapping[str, Any]:
        self.calls.append(dict(payload))
        if self.failure_reason == "outcome_unknown":
            self.terminal_move = self._move(MoveState.RUNNING)
            raise SequentialMoveOutcomeUnknown("fixture outcome is unknown")
        if self.raise_unexpected:
            self.terminal_move = self._move(MoveState.RUNNING)
            raise MemoryError("fixture callback boundary failed")
        if self.failure_reason is not None:
            self.terminal_move = self._move(MoveState.FAILED)
            raise SequentialNativeToolCallbackUnavailable(self.failure_reason)
        self.terminal_move = self._move(MoveState.COMPLETED)
        return self.result

    def freeze(self) -> None:
        self.frozen = True

    def _move(self, state: MoveState) -> Move:
        sequence = self.next_sequence
        self.next_sequence += 1
        return Move(
            id=f"12121212-1212-4212-8212-{sequence:012d}",
            run_id=_RUN_ID,
            sequence=sequence,
            move_type=self.role.move_type,
            state=state,
            payload={},
            created_at="2026-08-01T00:00:00Z",
            updated_at="2026-08-01T00:00:01Z",
        )


class _FakeWorkerSession:
    def __init__(
        self,
        *,
        evidence: _AgentRunSequentialWorkerTerminationEvidence,
    ) -> None:
        self.evidence = evidence
        self.terminate_count = 0
        self.terminated = threading.Event()
