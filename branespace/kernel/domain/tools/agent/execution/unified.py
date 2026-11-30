"""Values for the opt-in unified model proposal ABI; never effect authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.models.model_inference_tools import ModelAssistantOutput
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolModelCallbackResult,
    ToolObservation,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

__all__ = ("UnifiedToolModelCallbackResult", "ValidatedOperationProposal")


@dataclass(frozen=True, slots=True, repr=False)
class ValidatedOperationProposal:
    """One validated suggestion; only its exact pending host callback may act."""

    operation: str
    arguments: Mapping[str, Any]
    model_call_id: str

    def __post_init__(self) -> None:
        if self.operation not in (
            "computer.execute",
            "image.generate",
            "web.search",
            "computer.acquire_artifact",
            "skill.read",
        ) or not isinstance(self.arguments, Mapping):
            raise ValueError("unified operation proposal is invalid.")
        require_correlation_id(self.model_call_id)
        object.__setattr__(
            self,
            "arguments",
            bounded_json_value(self.arguments, maximum_bytes=524_288),
        )


@dataclass(frozen=True, slots=True, repr=False)
class UnifiedToolModelCallbackResult:
    """One v4 model result and the existing opaque host transcript identity."""

    result: (
        ModelAssistantOutput | ValidatedToolProposal | ToolObservation | ValidatedOperationProposal
    )
    transcript: ToolTranscriptHandle

    def __post_init__(self) -> None:
        if type(self.transcript) is not ToolTranscriptHandle:
            raise ValueError("unified model callback result is invalid.")
        if type(self.result) is not ValidatedOperationProposal:
            ToolModelCallbackResult(self.result, self.transcript)
