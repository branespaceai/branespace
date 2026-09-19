from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import authority_selection
from branespace.app.services.agents.runs.sequential.preparation.initial.authority_selection import (
    SequentialAgentRunAuthoritySelectionUnavailable,
    prepare_sequential_agent_run_authority_selection,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import _prepared


class SequentialAuthoritySelectionPreparationTests(unittest.TestCase):
    def test_missing_or_inactive_v2_worker_profile_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = object.__new__(MountedPluginRuntime)
            with (
                patch.object(
                    authority_selection,
                    "_sequential_exact_host_loading_result",
                    return_value=PluginRuntimeLoadingResult.empty(),
                ),
                patch.object(
                    authority_selection,
                    "_exact_worker_facet",
                    side_effect=LookupError("worker is inactive"),
                ),
                self.assertRaises(SequentialAgentRunAuthoritySelectionUnavailable),
            ):
                prepare_sequential_agent_run_authority_selection(
                    home=root,
                    plugin_source_roots=(root,),
                    mounted_runtime=runtime,
                    agent_provider_id="fixture.agent",
                    model_provider_id="fixture.model",
                    model_id="fixture:model",
                    execution_profile=(
                        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
                    ),
                    memory_selection=None,
                    image_generation_selection=None,
                    web_search_selection=None,
                )

    def test_native_tool_selector_requires_exact_provider_plugin_and_model(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        binding = prepared.binding.payload
        exact = (
            binding["provider_id"],
            binding["provider_plugin_id"],
            binding["model_id"],
        )
        with patch.object(
            authority_selection,
            "prepare_sequential_native_tool",
            return_value=prepared,
        ):
            resolved = authority_selection._prepare_optional_tool(
                selection=exact,
                capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                app_home=Path("/tmp"),
                roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
            )
            self.assertIs(resolved, prepared)

            for drifted in (
                ("other.provider", exact[1], exact[2]),
                (exact[0], "other.plugin", exact[2]),
                (exact[0], exact[1], "other-model"),
            ):
                with (
                    self.subTest(selection=drifted),
                    self.assertRaises(ValueError),
                ):
                    authority_selection._prepare_optional_tool(
                        selection=drifted,
                        capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                        app_home=Path("/tmp"),
                        roots=(),
                        mounted_runtime=object.__new__(MountedPluginRuntime),
                    )

        with (
            patch.object(
                authority_selection,
                "prepare_sequential_native_tool",
                return_value=None,
            ),
            self.assertRaises(ValueError),
        ):
            authority_selection._prepare_optional_tool(
                selection=exact,
                capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                app_home=Path("/tmp"),
                roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
            )


if __name__ == "__main__":
    unittest.main()
