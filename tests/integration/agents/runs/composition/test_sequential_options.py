from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.inspection.options import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
    query_sequential_run_composition_options,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
    ModelProviderOptionsResult,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from tests.integration.substrate.persistence import test_conversation_storage as _storage_base
from tests.integration.substrate.persistence import test_runtime_storage as _runtime_base
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plans import (
    _provider_id,
)

_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': 'unused'}]}\n"
)
_MEMORY_SCOPE_ID = "fixture.memory.scope.personal.v1"
_PRIVATE_MARKER = "private-query-failure-e91ac2"


class SequentialAgentCompositionOptionsTests(unittest.TestCase):
    def test_empty_model_candidates_stay_empty_without_fallback(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
            patch(
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _unavailable_model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                ),
            ),
        ):
            candidate = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            result = _query(fixture, memory_scope_candidates=(candidate,))

            self.assertIs(result.state, SequentialRunCompositionOptionsState.READY)
            assert result.options is not None
            self.assertEqual(result.options.model_options, ())
            self.assertEqual(result.options.memory_bound_options, ())
            self.assertEqual(len(result.options.computer_options), 1)

            with patch(
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _unavailable_model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                    reason=_PRIVATE_MARKER,
                ),
            ):
                malformed = _query(fixture)
            self.assertIs(
                malformed.state,
                SequentialRunCompositionOptionsState.UNAVAILABLE,
            )
            self.assertEqual(
                malformed.reason,
                SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
            )
            self.assertNotIn(_PRIVATE_MARKER, repr(malformed))


def _query(
    fixture: SequentialRuntimeFixture,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    memory_scope_candidates: tuple[SequentialRunMemoryScopeCandidate, ...] = (),
    exact_model_provider_id: str | None = None,
    exact_model_id: str | None = None,
    exact_model_only: bool = False,
):
    return query_sequential_run_composition_options(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        agent_provider_id=agent_provider_id,
        memory_scope_candidates=memory_scope_candidates,
        exact_model_provider_id=exact_model_provider_id,
        exact_model_id=exact_model_id,
        exact_model_only=exact_model_only,
    )


def _unavailable_model_options_result(
    fixture: SequentialRuntimeFixture,
    *,
    requested_provider_id: str,
    reason: str = MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
) -> ModelProviderOptionsResult:
    return ModelProviderOptionsResult(
        app_home=fixture.app_home,
        state=MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
        reason=reason,
        requested_provider_id=requested_provider_id,
        provider_id=None,
        provider_plugin_id=None,
        capability_name=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        provider_artifact_digest=None,
        options=(),
    )


if __name__ == "__main__":
    unittest.main()


class SelectedSequentialOptionsContract:
    def test_real_selected_model_computer_options_and_partial_profile_guards(self):
        from branespace.app.services.agents.sequential_presets import (
            create_sequential_agent_run_composition_preset_v5,
            inspect_sequential_agent_run_composition_preset_availability,
        )
        from branespace.app.services.agents.sequential_presets.storage import (
            select_sequential_profile_storage,
        )
        from branespace.app.services.extensions.runtime import (
            load_plugin_runtime_providers,
            mount_plugin_runtime,
        )
        from tests.support.agents.sequential import runtime as sequential
        from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir)
            call_log = source / "computer-calls.log"
            sequential._write_computer_plugin(
                source,
                response_payload={"schema_version": 1, "outcome": "launch_failed"},
                call_log_path=call_log,
            )
            roots = (
                CORE_PLUGIN_SOURCE_ROOT,
                Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]),
                source,
            )
            agent_plugin = "ai.branespace.core.agentic_engine"
            agent_provider = agent_plugin + ".agent_run.sequential_trusted_host"
            model_plugin = "ai.branespace.provider.openai"
            model_provider = model_plugin + ".default"
            compaction_plugin = "ai.branespace.context.compaction"
            for plugin in (
                model_plugin,
                compaction_plugin,
                sequential.COMPUTER_PLUGIN_ID,
                agent_plugin,
            ):
                result = _runtime_base.RuntimeStorageContract.activate(self, plugin, roots)
                self.assertTrue(result.activated, result.failure_detail)
            runtime = load_plugin_runtime_providers(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
            )
            mounted = mount_plugin_runtime(
                home=self.home, source_roots=roots, loading_result=runtime
            )
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
            context = select_sequential_profile_storage(self.home, self.provider)
            args = dict(
                home=self.home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                agent_provider_id=agent_provider,
                exact_model_provider_id=model_provider,
                exact_model_id="gpt-5.6",
                exact_model_only=True,
                storage_context=context,
            )
            result = query_sequential_run_composition_options(**args)
            self.assertEqual(
                result.state, SequentialRunCompositionOptionsState.READY, result.reason
            )
            self.assertEqual(result.options.model_options[0].model_id, "gpt-5.6")
            self.assertEqual(len(result.options.computer_options), 1)
            created = create_sequential_agent_run_composition_preset_v5(
                home=self.home,
                storage_provider=self.provider,
                display_name="Selected profile",
                agent_provider_id=agent_provider,
                agent_provider_plugin_id=agent_plugin,
                model_provider_id=model_provider,
                model_provider_plugin_id=model_plugin,
                model_id="gpt-5.6",
                memory_mode="disabled",
                memory_plugin_id=None,
                memory_recall_provider_id=None,
                memory_observe_provider_id=None,
                memory_scope_id=None,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                computer_selection_id=result.options.computer_options[0].computer_selection_id,
                command_origin="local.cli",
            ).preset
            availability_args = dict(
                home=self.home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                storage_context=context,
            )
            available = inspect_sequential_agent_run_composition_preset_availability(
                created,
                **availability_args,
            )
            self.assertEqual(available.state, "available", available.reason)
            with (
                patch(
                    "branespace.app.services.agents.sequential_presets.availability."
                    "prepare_sequential_memory_child_authority",
                    side_effect=AssertionError("partial profile must not prepare local Memory"),
                ),
                patch(
                    "branespace.app.services.agents.sequential_presets.availability."
                    "resolve_agent_tool_provider_option",
                    side_effect=AssertionError(
                        "partial profile must not inspect local tool checks"
                    ),
                ),
            ):
                for replacement in (
                    {"memory_mode": "bound", "memory_plugin_id": "fixture.memory"},
                    {"image_generation_provider_id": "fixture.image"},
                    {"web_search_provider_id": "fixture.search"},
                ):
                    blocked = inspect_sequential_agent_run_composition_preset_availability(
                        replace(created, **replacement),
                        **availability_args,
                    )
                    self.assertEqual(blocked.state, "indeterminate")
            candidates = (
                SequentialRunMemoryScopeCandidate(
                    memory_recall_provider_id="fixture.memory.recall",
                    memory_observe_provider_id="fixture.memory.observe",
                    memory_scope_id="fixture.memory.scope",
                ),
            )
            blocked = query_sequential_run_composition_options(
                **args,
                memory_scope_candidates=candidates,
            )
            self.assertEqual(blocked.state, SequentialRunCompositionOptionsState.READY)
            self.assertEqual(blocked.options.memory_bound_options, ())
            disable_plugin(
                home=self.home,
                storage_provider=self.provider,
                plugin_id=model_plugin,
                command_origin="local.cli",
            )
            stale = query_sequential_run_composition_options(**args)
            self.assertEqual(stale.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
            self.assertFalse(call_log.exists())
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"), "standalone source not supplied"
)
class SQLiteSelectedSequentialOptionsTests(SelectedSequentialOptionsContract, unittest.TestCase):
    setUp = _runtime_base.SQLiteRuntimeStorageTests.setUp
    reopen = _runtime_base.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL/source not supplied",
)
class PostgreSQLSelectedSequentialOptionsTests(
    SelectedSequentialOptionsContract, unittest.TestCase
):
    setUp = _storage_base.PostgreSQLConversationStorageTests.setUp
    reopen = _storage_base.PostgreSQLConversationStorageTests.reopen
