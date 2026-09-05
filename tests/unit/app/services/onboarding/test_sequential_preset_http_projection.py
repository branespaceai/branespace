from __future__ import annotations

from unittest import TestCase

from branespace.surfaces.http.features.sequential_agent_run_composition_presets.contracts import (
    SequentialAgentRunCompositionPresetListProjection,
    SequentialAgentRunCompositionPresetProjection,
)
from branespace.surfaces.http.features.sequential_agent_run_composition_presets.schemas import (
    SequentialAgentRunCompositionPresetListResponse,
)

V1_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v1"
V1_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
V2_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v2"
V2_EXECUTION_PROFILE = "agent.run.sequential.conversation_tools_trusted_host.v3"
V3_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v3"
V3_EXECUTION_PROFILE = "agent.run.sequential.conversation_tools_trusted_host.v4"
TOOL_FIELDS = {
    "image_generation_provider_id",
    "image_generation_provider_plugin_id",
    "image_generation_model_id",
    "web_search_provider_id",
    "web_search_provider_plugin_id",
    "web_search_model_id",
}


class SequentialPresetHttpProjectionTests(TestCase):
    def test_mixed_list_keeps_historical_shapes_and_exposes_current_v3(self) -> None:
        v1 = _projection(
            family=V1_FAMILY,
            execution_profile=V1_EXECUTION_PROFILE,
            preset_id=f"preset_{'1' * 32}",
        )
        v2 = _projection(
            family=V2_FAMILY,
            execution_profile=V2_EXECUTION_PROFILE,
            preset_id=f"preset_{'2' * 32}",
            image_generation_provider_id="example.provider.native.image",
            image_generation_provider_plugin_id="example.provider.native",
            image_generation_model_id="native-model-v1",
            web_search_provider_id="example.provider.native.web",
            web_search_provider_plugin_id="example.provider.native",
            web_search_model_id="native-model-v1",
        )
        v3 = _projection(
            family=V3_FAMILY,
            execution_profile=V3_EXECUTION_PROFILE,
            preset_id=f"preset_{'3' * 32}",
        )

        payload = SequentialAgentRunCompositionPresetListResponse.from_projection(
            SequentialAgentRunCompositionPresetListProjection(
                family=V1_FAMILY,
                execution_profile=V1_EXECUTION_PROFILE,
                limit=100,
                returned_count=3,
                next_after_preset_id=None,
                default=None,
                presets=(v1, v2, v3),
            )
        ).model_dump()

        self.assertTrue(TOOL_FIELDS.isdisjoint(payload["presets"][0]))
        self.assertEqual(
            {key: payload["presets"][1][key] for key in TOOL_FIELDS},
            {
                "image_generation_provider_id": "example.provider.native.image",
                "image_generation_provider_plugin_id": "example.provider.native",
                "image_generation_model_id": "native-model-v1",
                "web_search_provider_id": "example.provider.native.web",
                "web_search_provider_plugin_id": "example.provider.native",
                "web_search_model_id": "native-model-v1",
            },
        )
        self.assertEqual(payload["presets"][2]["family"], V3_FAMILY)
        self.assertEqual(payload["presets"][2]["execution_profile"], V3_EXECUTION_PROFILE)


def _projection(
    *,
    family: str,
    execution_profile: str,
    preset_id: str,
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> SequentialAgentRunCompositionPresetProjection:
    return SequentialAgentRunCompositionPresetProjection(
        family=family,
        execution_profile=execution_profile,
        preset_id=preset_id,
        display_name="Standard agent",
        agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
        model_provider_id="example.provider.native.default",
        model_provider_plugin_id="example.provider.native",
        model_id="native-model-v1",
        memory_mode="bound",
        memory_plugin_id="ai.branespace.memory.local_vector",
        memory_recall_provider_id="ai.branespace.memory.local_vector.recall",
        memory_observe_provider_id="ai.branespace.memory.local_vector.observe",
        memory_scope_id="default",
        computer_resource_reference="11111111-1111-4111-8111-111111111111",
        computer_selection_id=None,
        revision=f"rev_{'a' * 32}",
        status="active",
        created_at="2026-08-29T00:00:00.000000Z",
        updated_at="2026-08-29T00:00:00.000000Z",
        deleted_at=None,
        availability="available",
        availability_reason=None,
        image_generation_provider_id=image_generation_provider_id,
        image_generation_provider_plugin_id=image_generation_provider_plugin_id,
        image_generation_model_id=image_generation_model_id,
        web_search_provider_id=web_search_provider_id,
        web_search_provider_plugin_id=web_search_provider_plugin_id,
        web_search_model_id=web_search_model_id,
    )
