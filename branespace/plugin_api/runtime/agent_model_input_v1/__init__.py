"""Optional plugin-selected composition of exact host-owned model input handles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.agent_tools.execution.worker_values import (
    ToolModelCallbackResult,
    ToolTranscriptHandle,
)

__all__ = ("AgentModelInputContextV1",)


class AgentModelInputContextV1(Protocol):
    """Opt-in composition ABI; a structural implementation grants no authority."""

    def invoke_bound_composed_tool_model_inference(
        self,
        *,
        layout: tuple[Any, ...],
        generation: Mapping[str, Any],
        transcript: ToolTranscriptHandle | None = None,
    ) -> ToolModelCallbackResult: ...
