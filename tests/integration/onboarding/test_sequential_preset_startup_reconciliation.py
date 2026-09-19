from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agent_run_composition_presets import (
    create_agent_run_composition_preset,
)
from branespace.app.services.agent_sessions import AgentSessionService
from branespace.app.services.onboarding.runtime_reconciliation import (
    reconcile_sequential_preset_computer_selections,
)
from branespace.app.services.sequential_agent_run_composition_presets import (
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SequentialAgentRunCompositionPresetDocumentV4,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_HTTP_COMMAND_ORIGIN,
)

COMPUTER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000001"
COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + "a" * 64)
PRESET_ID = "preset_" + "1" * 32
BASE_PRESET_ID = "preset_" + "2" * 32
WEB_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000163"
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"


class SequentialPresetStartupReconciliationTests(unittest.TestCase):
    def test_live_v4_reference_migrates_default_once_and_second_run_is_idempotent(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            with closing(connect_database(database_path(home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                legacy = store.create(
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocumentV4(
                        display_name="local qwen3.8 27b mxfp8",
                        agent_provider_id=(
                            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
                        ),
                        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                        model_provider_id="ai.branespace.provider.ollama.local",
                        model_provider_plugin_id="ai.branespace.provider.ollama",
                        model_id="qwen3.8:27b-mxfp8",
                        memory_mode="disabled",
                        memory_plugin_id=None,
                        memory_recall_provider_id=None,
                        memory_observe_provider_id=None,
                        memory_scope_id=None,
                        computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
                        image_generation_provider_id=None,
                        image_generation_provider_plugin_id=None,
                        image_generation_model_id=None,
                        web_search_provider_id=None,
                        web_search_provider_plugin_id=None,
                        web_search_model_id=None,
                    ),
                    revision="rev_" + "1" * 32,
                    timestamp="2026-09-05T10:00:00.000Z",
                )
                store.set_default(
                    preset_id=legacy.preset_id,
                    preset_revision=legacy.revision,
                    timestamp="2026-09-05T10:01:00.000Z",
                )
                connection.commit()
            resolved_references: list[str] = []

            def resolve_selection(*, resource_reference: str, **_kwargs: object):
                resolved_references.append(resource_reference)
                return COMPUTER_SELECTION_ID

            runtime = SimpleNamespace(
                computer_resources=SimpleNamespace(
                    resolve_current_selection_id_for_resource_reference=resolve_selection,
                )
            )

            self.assertTrue(
                reconcile_sequential_preset_computer_selections(
                    home=home,
                    mounted_runtime=runtime,
                )
            )
            migrated = get_sequential_agent_run_composition_preset(
                home=home,
                preset_id=PRESET_ID,
            )
            default_after_migration = list_sequential_agent_run_composition_presets(
                home=home,
                limit=1,
            ).default

            self.assertFalse(
                reconcile_sequential_preset_computer_selections(
                    home=home,
                    mounted_runtime=runtime,
                )
            )
            after_second_run = get_sequential_agent_run_composition_preset(
                home=home,
                preset_id=PRESET_ID,
            )
            default_after_second_run = list_sequential_agent_run_composition_presets(
                home=home,
                limit=1,
            ).default

        self.assertEqual(resolved_references, [COMPUTER_RESOURCE_REFERENCE])
        self.assertEqual(migrated.family, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5)
        self.assertEqual(migrated.display_name, legacy.document.display_name)
        self.assertEqual(migrated.computer_selection_id, COMPUTER_SELECTION_ID.value)
        self.assertIsNotNone(default_after_migration)
        self.assertEqual(default_after_migration.preset_id, PRESET_ID)
        self.assertEqual(default_after_migration.preset_revision, migrated.revision)
        self.assertEqual(after_second_run.revision, migrated.revision)
        self.assertEqual(default_after_second_run, default_after_migration)

    def test_interrupted_v4_turn_is_migrated_before_worker_dispatch_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(home)
            base = create_agent_run_composition_preset(
                home=home,
                display_name="Companion profile",
                agent_provider_id="ai.branespace.core.agentic_engine.default",
                agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                model_provider_id="ai.branespace.provider.ollama.local",
                model_provider_plugin_id="ai.branespace.provider.ollama",
                model_id="qwen3.8:27b-mxfp8",
                command_origin="local.cli",
                actor_id="local.node.operator",
                preset_id_factory=lambda: BASE_PRESET_ID,
            ).preset
            with closing(connect_database(database_path(home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                legacy = store.create(
                    preset_id=PRESET_ID,
                    document=SequentialAgentRunCompositionPresetDocumentV4(
                        display_name="local qwen3.8 27b mxfp8",
                        agent_provider_id=(
                            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
                        ),
                        agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                        model_provider_id="ai.branespace.provider.ollama.local",
                        model_provider_plugin_id="ai.branespace.provider.ollama",
                        model_id="qwen3.8:27b-mxfp8",
                        memory_mode="disabled",
                        memory_plugin_id=None,
                        memory_recall_provider_id=None,
                        memory_observe_provider_id=None,
                        memory_scope_id=None,
                        computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
                        image_generation_provider_id=None,
                        image_generation_provider_plugin_id=None,
                        image_generation_model_id=None,
                        web_search_provider_id=None,
                        web_search_provider_plugin_id=None,
                        web_search_model_id=None,
                    ),
                    revision="rev_" + "3" * 32,
                    timestamp="2026-09-05T10:00:00.000Z",
                )
                connection.commit()

            service = AgentSessionService(
                app_home=home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="test:startup-reconciliation",
                idempotency_key="create-interrupted-v4-session",
            ).session
            legacy_selection = AgentSessionTurnSelection(
                preset_id=legacy.preset_id,
                preset_revision=legacy.revision,
                preset_display_name=legacy.document.display_name,
                agent_provider_id=legacy.document.agent_provider_id,
                agent_provider_plugin_id=legacy.document.agent_provider_plugin_id,
                model_provider_id=legacy.document.model_provider_id,
                model_provider_plugin_id=legacy.document.model_provider_plugin_id,
                model_id=legacy.document.model_id,
            )
            # Emulate the legacy binary's acceptance boundary; current code
            # correctly refuses new v4 submissions.
            with patch.object(
                service,
                "_selection_from_current_sequential_preset",
                return_value=(
                    legacy_selection,
                    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
                ),
            ):
                submitted = service.submit_turn(
                    session_id=session.session_id,
                    preset_id=base.preset_id,
                    preset_revision=base.revision,
                    sequential_preset_id=legacy.preset_id,
                    sequential_preset_revision=legacy.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda: None,
                    model_id=None,
                    text_blocks=("Interrupted before Core restart",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope="test:startup-reconciliation",
                    idempotency_key="submit-interrupted-v4-turn",
                ).turn
            claimed = service.claim_next_turn(generation_id=new_worker_generation_id())
            self.assertIsNotNone(claimed)

            resolved_references: list[str] = []

            def resolve_selection(*, resource_reference: str, **_kwargs: object):
                resolved_references.append(resource_reference)
                return COMPUTER_SELECTION_ID

            runtime = SimpleNamespace(
                computer_resources=SimpleNamespace(
                    resolve_current_selection_id_for_resource_reference=resolve_selection,
                )
            )
            self.assertFalse(
                reconcile_sequential_preset_computer_selections(
                    home=home,
                    mounted_runtime=runtime,
                )
            )
            fenced = get_sequential_agent_run_composition_preset(
                home=home,
                preset_id=PRESET_ID,
            )
            self.assertEqual(
                fenced.family,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
            )
            observed_recovery_states: list[str] = []

            def reconcile_after_recovery() -> None:
                recovered = service.get_turn(
                    session_id=session.session_id,
                    turn_id=submitted.turn_id,
                )
                observed_recovery_states.append(recovered.state)
                reconcile_sequential_preset_computer_selections(
                    home=home,
                    mounted_runtime=runtime,
                )

            worker = AgentSessionWorker(
                service=service,
                command=SimpleNamespace(),
                authority_scope="test:startup-reconciliation",
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start(
                    post_recovery_reconciliation=reconcile_after_recovery,
                )
                await worker.stop()

            asyncio.run(exercise())
            recovered = service.get_turn(
                session_id=session.session_id,
                turn_id=submitted.turn_id,
            )
            migrated = get_sequential_agent_run_composition_preset(
                home=home,
                preset_id=PRESET_ID,
            )

        self.assertEqual(
            observed_recovery_states,
            [AgentSessionTurnState.OUTCOME_UNKNOWN.value],
        )
        self.assertEqual(recovered.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(resolved_references, [COMPUTER_RESOURCE_REFERENCE])
        self.assertEqual(migrated.family, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5)
        self.assertEqual(migrated.computer_selection_id, COMPUTER_SELECTION_ID.value)


if __name__ == "__main__":
    unittest.main()
