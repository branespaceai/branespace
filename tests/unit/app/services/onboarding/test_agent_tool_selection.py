from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
)
from branespace.app.services.onboarding.agent_tool_selection import (
    resolve_standard_agent_tool_selections,
)

MODULE = "branespace.app.services.onboarding.agent_tool_selection"


class StandardAgentToolSelectionTests(TestCase):
    def test_prefers_tools_owned_by_the_selected_model_provider(self) -> None:
        plugin_id = "example.provider.native"
        image = _authority(
            provider_id="example.provider.native.image",
            provider_plugin_id=plugin_id,
            capability_name="image.generate",
        )
        web = _authority(
            provider_id="example.provider.native.web",
            provider_plugin_id=plugin_id,
            capability_name="web.search",
        )
        unrelated = _authority(
            provider_id="example.provider.other.image",
            provider_plugin_id="example.provider.other",
            capability_name="image.generate",
        )
        runtime = _runtime(image, web, unrelated)

        with patch(
            f"{MODULE}.resolve_agent_tool_provider_option",
            return_value=SimpleNamespace(),
        ) as resolve:
            selections = resolve_standard_agent_tool_selections(
                home=None,
                plugin_source_roots=(),
                mounted_runtime=runtime,
                model_provider_plugin_id=plugin_id,
                model_id="native-model-v1",
            )

        self.assertEqual(
            selections,
            {
                "image_generation_provider_id": "example.provider.native.image",
                "image_generation_provider_plugin_id": plugin_id,
                "image_generation_model_id": "native-model-v1",
                "web_search_provider_id": "example.provider.native.web",
                "web_search_provider_plugin_id": plugin_id,
                "web_search_model_id": "native-model-v1",
            },
        )
        self.assertEqual(resolve.call_count, 2)
        self.assertEqual(
            {call.kwargs["provider_id"] for call in resolve.call_args_list},
            {"example.provider.native.image", "example.provider.native.web"},
        )

    def test_independent_web_search_requires_one_available_target(self) -> None:
        for case, targets, selected in (
            ("ready", ("brave-llm-context-v1",), "brave-llm-context-v1"),
            ("unconfigured", (), None),
            ("ambiguous", ("search-target-a", "search-target-b"), None),
        ):
            with self.subTest(case=case):
                brave = _authority(
                    provider_id="example.search.brave.web",
                    provider_plugin_id="example.search.brave",
                    capability_name="web.search",
                )
                runtime = _runtime(brave)
                options = tuple(
                    SimpleNamespace(option=SimpleNamespace(model_id=target)) for target in targets
                )
                with (
                    patch(f"{MODULE}.resolve_agent_tool_provider_option", return_value=None),
                    patch(
                        f"{MODULE}.list_available_agent_tool_provider_options", return_value=options
                    ) as list_options,
                ):
                    selections = resolve_standard_agent_tool_selections(
                        home=None,
                        plugin_source_roots=(),
                        mounted_runtime=runtime,
                        model_provider_plugin_id="example.provider.ollama",
                        model_id="qwen3:8b",
                    )

                list_options.assert_called_once_with(
                    home=None,
                    plugin_source_roots=(),
                    mounted_runtime=runtime,
                    capability_name="web.search",
                    provider_id=brave.provider_id,
                    provider_plugin_id=brave.provider_plugin_id,
                    vault=None,
                )
                self.assertEqual(
                    selections,
                    {
                        "image_generation_provider_id": None,
                        "image_generation_provider_plugin_id": None,
                        "image_generation_model_id": None,
                        "web_search_provider_id": brave.provider_id if selected else None,
                        "web_search_provider_plugin_id": brave.provider_plugin_id
                        if selected
                        else None,
                        "web_search_model_id": selected,
                    },
                )

    def test_omits_ambiguous_available_provider_owned_routes(self) -> None:
        plugin_id = "example.provider.native"
        runtime = _runtime(
            _authority(
                provider_id="example.provider.native.image.alpha",
                provider_plugin_id=plugin_id,
                capability_name="image.generate",
            ),
            _authority(
                provider_id="example.provider.native.image.beta",
                provider_plugin_id=plugin_id,
                capability_name="image.generate",
            ),
        )

        with (
            patch(
                f"{MODULE}.resolve_agent_tool_provider_option",
                return_value=SimpleNamespace(),
            ),
        ):
            selections = resolve_standard_agent_tool_selections(
                home=None,
                plugin_source_roots=(),
                mounted_runtime=runtime,
                model_provider_plugin_id=plugin_id,
                model_id="native-model-v1",
            )

        self.assertIsNone(selections["image_generation_provider_id"])

    def test_two_search_providers_leave_the_independent_image_role_available(self) -> None:
        authorities = tuple(
            _authority(
                provider_id=f"example.{name}.tool",
                provider_plugin_id=f"example.{name}",
                capability_name=capability,
            )
            for name, capability in (
                ("search_a", "web.search"),
                ("search_b", "web.search"),
                ("image", "image.generate"),
            )
        )
        with patch(
            f"{MODULE}.list_available_agent_tool_provider_options",
            return_value=(SimpleNamespace(option=SimpleNamespace(model_id="ready")),),
        ):
            selections = resolve_standard_agent_tool_selections(
                home=None,
                plugin_source_roots=(),
                mounted_runtime=_runtime(*authorities),
                model_provider_plugin_id="example.model",
                model_id="chat",
            )
        self.assertIsNone(selections["web_search_provider_id"])
        self.assertEqual(selections["image_generation_provider_id"], "example.image.tool")


def _authority(
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
) -> AgentToolProviderAuthorityDescriptor:
    return AgentToolProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        provider_class="cloud_api",
        data_egress_class="external_provider",
    )


def _runtime(*authorities: AgentToolProviderAuthorityDescriptor) -> SimpleNamespace:
    return SimpleNamespace(
        loading_result=SimpleNamespace(agent_tool_authorities=authorities),
    )
