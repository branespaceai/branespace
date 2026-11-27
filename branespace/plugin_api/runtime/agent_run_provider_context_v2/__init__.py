"""Finite Agent worker v2 ABI; this leaf exposes no host or provider dispatcher."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    AgentComputerArtifactRequest as ComputerArtifactAcquisitionRequest,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition import (
    ComputerArtifactAcquisitionResult,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    BoundToolDefinition,
    ToolHandle,
    ToolInvocationResult,
    ToolModelCallbackResult,
    ToolObservation,
    ToolProposalHandle,
    ToolResultHandle,
    ToolTranscriptHandle,
    ValidatedToolProposal,
)

__all__ = (
    "AgentComputerArtifactContextV1",
    "AgentRunProviderContextV2",
    "ComputerArtifactAcquisitionRequest",
    "ComputerArtifactAcquisitionResult",
    "BoundToolDefinition",
    "ToolHandle",
    "ToolInvocationResult",
    "ToolModelCallbackResult",
    "ToolObservation",
    "ToolProposalHandle",
    "ToolResultHandle",
    "ToolTranscriptHandle",
    "ValidatedToolProposal",
)


class AgentComputerArtifactContextV1(Protocol):
    """Optional host-selected acquisition; availability is neither consent nor authority."""

    @property
    def computer_artifact_acquisition_available(self) -> bool: ...

    def acquire_computer_artifact(self, request: Mapping[str, Any], /) -> Mapping[str, Any]:
        """Capture an exact file for the conversation or request separate model inspection."""
        ...


class AgentRunProviderContextV2(Protocol):
    """Structural worker contract. Implementing this Protocol creates no authority."""

    @property
    def schema_id(self) -> str: ...

    @property
    def schema_version(self) -> int: ...

    @property
    def execution_profile(self) -> str: ...

    @property
    def binding_digest(self) -> str: ...

    @property
    def conversation_history_handles(self) -> tuple[Any, ...]:
        """Host-owned history placement; include each handle once in the model layout."""
        ...

    @property
    def memory_mode(self) -> str: ...

    @property
    def plugin_settings(self) -> Mapping[str, Any]: ...

    @property
    def computer_plan(self) -> Mapping[str, Any]: ...

    @property
    def image_generation_available(self) -> bool: ...

    @property
    def web_search_available(self) -> bool: ...

    @property
    def activity_available(self) -> bool: ...

    @property
    def maximum_model_rounds(self) -> int:
        """Captured host policy ceiling for model callbacks in this Run."""
        ...

    @property
    def tool_definitions(self) -> tuple[BoundToolDefinition, ...]: ...

    @property
    def tool_definition_set_digest(self) -> str: ...

    def seal_base_blocks(self, blocks: Any, /) -> tuple[Any, ...]: ...

    def seal_transient_blocks(self, blocks: Any, /) -> tuple[Any, ...]: ...

    def settled_result_context(self, *, role: str, operation_ordinal: int) -> tuple[Any, ...]:
        """Place one host-retained completed result; cannot author or replay an effect."""
        ...

    def recall_bound_memory(self) -> Mapping[str, Any]: ...

    def execute_bound_computer(self, *, request: Any) -> Mapping[str, Any]: ...

    def generate_bound_image(self, *, prompt: str, display_name: str) -> Mapping[str, Any]: ...

    def search_bound_web(self, *, query: str) -> Mapping[str, Any]: ...

    def emit_activity(self, kind: str, payload: Any, /) -> None: ...

    def invoke_bound_tool_model_inference(
        self,
        *,
        layout: tuple[Any, ...],
        generation: Mapping[str, Any],
        transcript: ToolTranscriptHandle | None = None,
    ) -> ToolModelCallbackResult: ...

    def invoke_bound_tool(
        self,
        *,
        proposal: ToolProposalHandle,
        tool: ToolHandle,
        arguments: Mapping[str, Any],
    ) -> ToolInvocationResult: ...
