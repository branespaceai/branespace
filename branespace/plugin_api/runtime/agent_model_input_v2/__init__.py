"""Explicit Engine instruction selection over exact host-owned input handles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolModelCallbackResult,
    ToolTranscriptHandle,
)

__all__ = ("AgentModelInputContextV2",)


class AgentModelInputContextV2(Protocol):
    """Opt-in instruction ABI; a structural implementation grants no authority."""

    def invoke_bound_instruction_tool_model_inference(
        self,
        *,
        instructions: tuple[Any, ...],
        layout: tuple[Any, ...],
        generation: Mapping[str, Any],
        transcript: ToolTranscriptHandle | None = None,
    ) -> ToolModelCallbackResult: ...
