from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import branespace.app.services.agents.sequential_presets as preset_commands
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetCommandConflict,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.agents.sequential_presets.commands import (
    replace_sequential_agent_run_composition_preset_family_v3,
)
from branespace.data_layer.sqlite.agents.sequential_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.runs.composition.sequential_revision_fixtures import _seed_preset
from tests.support.substrate.home import initialized_home

V2_PRESET_ID = "preset_22222222222222222222222222222222"
INFERENCE_PRESET_ID = "preset_11111111111111111111111111111111"
V2_REVISION = "rev_22222222222222222222222222222222"
COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"
ACTOR_ID = "local.node.operator"


class SequentialAgentRunCompositionPresetV2Tests(unittest.TestCase):
    def test_v2_is_read_only_and_cannot_be_defaulted(self) -> None:
        self.assertFalse(
            hasattr(preset_commands, "create_sequential_agent_run_composition_preset_v2")
        )
        self.assertFalse(
            hasattr(preset_commands, "replace_sequential_agent_run_composition_preset_v2")
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            _seed_historical_v2(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                before_events = SQLiteEventStore(connection).list_events()

            reread = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=V2_PRESET_ID,
            )
            listing = list_sequential_agent_run_composition_presets(home=app_home)
            with self.assertRaises(SequentialAgentRunCompositionPresetCommandConflict):
                set_default_sequential_agent_run_composition_preset(
                    home=app_home,
                    preset_id=V2_PRESET_ID,
                    expected_revision=V2_REVISION,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=ACTOR_ID,
                )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(
            reread.family,
            "agent.run.composition_preset.sequential_trusted_host.v2",
        )
        self.assertEqual(
            reread.execution_profile,
            "agent.run.sequential.conversation_tools_trusted_host.v3",
        )
        self.assertEqual(listing.presets, (reread,))
        self.assertIsNone(listing.default)
        self.assertEqual(events, before_events)

    def test_kernel_rejects_create_and_replace_for_every_historical_family(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                events = SQLiteEventStore(connection)
                service = SequentialAgentRunCompositionPresetService(
                    presets=store,
                    events=events,
                    transactions=SQLiteUnitOfWork(connection),
                )
                for ordinal, document in enumerate(_historical_documents(), start=1):
                    with self.subTest(document_type=type(document).__name__):
                        existing_id = f"preset_{ordinal:032x}"
                        new_id = f"preset_{ordinal + 16:032x}"
                        revision = f"rev_{ordinal:032x}"
                        existing = _seed_preset(
                            connection,
                            preset_id=existing_id,
                            document=document,
                            revision=revision,
                            timestamp="2026-08-30T10:00:00.000Z",
                        )
                        before_events = events.list_events()

                        with self.assertRaisesRegex(
                            SequentialAgentRunCompositionPresetRevisionConflict,
                            "cannot be created",
                        ):
                            service.create(
                                preset_id=new_id,
                                document=document,
                                timestamp="2026-08-30T10:01:00.000Z",
                                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                                actor_id=ACTOR_ID,
                            )
                        with self.assertRaisesRegex(
                            SequentialAgentRunCompositionPresetRevisionConflict,
                            "cannot be replaced",
                        ):
                            service.replace(
                                preset_id=existing_id,
                                expected_revision=revision,
                                document=replace(document, display_name="Forbidden rewrite"),
                                timestamp="2026-08-30T10:02:00.000Z",
                                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                                actor_id=ACTOR_ID,
                            )

                        self.assertIsNone(store.get(new_id))
                        self.assertEqual(store.get(existing_id), existing)
                        self.assertEqual(events.list_events(), before_events)

    def test_family_transition_rejects_arbitrary_identity(self) -> None:
        with self.assertRaisesRegex(
            SequentialAgentRunCompositionPresetCommandConflict,
            "deterministic managed standard preset",
        ):
            replace_sequential_agent_run_composition_preset_family_v3(
                home=None,
                preset_id=V2_PRESET_ID,
                inference_preset_id=INFERENCE_PRESET_ID,
                expected_revision=V2_REVISION,
                **_document_values("Forbidden transition"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
            )


def _initialized_home(root: Path) -> Path:
    return initialized_home(root)


def _seed_historical_v2(app_home: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        _seed_preset(
            connection,
            preset_id=V2_PRESET_ID,
            document=_v2_document(),
            revision=V2_REVISION,
            timestamp="2026-08-30T10:00:00.000Z",
        )


def _v2_document() -> SequentialAgentRunCompositionPresetDocumentV2:
    return SequentialAgentRunCompositionPresetDocumentV2(
        **_document_values("Historical native tools")
    )


def _historical_documents() -> tuple[object, ...]:
    values = _document_values("Historical profile")
    v1_values = {
        key: value
        for key, value in values.items()
        if not key.startswith(("image_generation_", "web_search_"))
    }
    return (
        SequentialAgentRunCompositionPresetDocument(**v1_values),
        SequentialAgentRunCompositionPresetDocumentV2(**values),
        SequentialAgentRunCompositionPresetDocumentV3(**values),
        SequentialAgentRunCompositionPresetDocumentV4(**values),
    )


def _document_values(display_name: str) -> dict[str, str | None]:
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.6-terra",
        "memory_mode": "bound",
        "memory_plugin_id": "ai.branespace.memory.local_vector",
        "memory_recall_provider_id": "ai.branespace.memory.local_vector.recall",
        "memory_observe_provider_id": "ai.branespace.memory.local_vector.observe",
        "memory_scope_id": "default",
        "computer_resource_reference": COMPUTER_RESOURCE,
        "image_generation_provider_id": "ai.branespace.provider.openai.image_generation",
        "image_generation_provider_plugin_id": "ai.branespace.provider.openai",
        "image_generation_model_id": "gpt-5.6-terra",
        "web_search_provider_id": "ai.branespace.provider.openai.web_search",
        "web_search_provider_plugin_id": "ai.branespace.provider.openai",
        "web_search_model_id": "gpt-5.6-terra",
    }


if __name__ == "__main__":
    unittest.main()
