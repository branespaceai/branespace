from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV5,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)


def _document_v5(
    *,
    display_name: str,
    selection_digit: str,
) -> SequentialAgentRunCompositionPresetDocumentV5:
    return SequentialAgentRunCompositionPresetDocumentV5(
        **_common_document(display_name=display_name),
        computer_selection_id=_selection(selection_digit),
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
    )


def _common_document(*, display_name: str) -> dict[str, object]:
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.6-terra",
        "memory_mode": "disabled",
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
    }


def _selection(digit: str) -> ComputerSelectionId:
    return ComputerSelectionId(value="sha256:" + digit * 64)


if __name__ == "__main__":
    unittest.main()
