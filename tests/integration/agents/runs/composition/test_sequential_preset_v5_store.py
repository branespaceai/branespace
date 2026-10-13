from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.sequential_presets import (
    SQLiteSequentialAgentRunCompositionPresetStore,
    read_sequential_agent_run_composition_preset,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)

COMPUTER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000001"


class SQLiteSequentialCompositionPresetV5StoreTests(unittest.TestCase):
    def test_v5_create_replace_family_transition_and_historical_read_are_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            path = database_path(app_home)
            with closing(connect_database(path)) as connection:
                store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
                historical = store.create(
                    preset_id=_preset_id("1"),
                    document=_document_v4(display_name="Historical"),
                    revision=_revision("1"),
                    timestamp="2026-09-05T10:00:00.000Z",
                )
                _append_snapshot(connection, historical, "created")
                created = store.create(
                    preset_id=_preset_id("2"),
                    document=_document_v5(display_name="Current", selection_digit="a"),
                    revision=_revision("2"),
                    timestamp="2026-09-05T10:01:00.000Z",
                )
                _append_snapshot(connection, created, "created")
                replaced = store.replace(
                    preset_id=created.preset_id,
                    document=_document_v5(display_name="Updated", selection_digit="b"),
                    revision=_revision("3"),
                    timestamp="2026-09-05T10:02:00.000Z",
                )
                _append_snapshot(connection, replaced, "replaced")
                legacy_for_upgrade = store.create(
                    preset_id=_preset_id("4"),
                    document=_document_v4(display_name="Repair once"),
                    revision=_revision("4"),
                    timestamp="2026-09-05T10:03:00.000Z",
                )
                _append_snapshot(connection, legacy_for_upgrade, "created")
                upgraded = store.replace_family(
                    preset_id=legacy_for_upgrade.preset_id,
                    expected_revision=legacy_for_upgrade.revision,
                    document=_document_v5(display_name="Repaired", selection_digit="c"),
                    revision=_revision("5"),
                    timestamp="2026-09-05T10:04:00.000Z",
                )
                _append_snapshot(connection, upgraded, "replaced")
                rows = connection.execute(
                    "SELECT preset_id, computer_resource_reference, computer_selection_id "
                    "FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                ).fetchall()
                connection.commit()

            read_historical = read_sequential_agent_run_composition_preset(
                path,
                preset_id=historical.preset_id,
            )
            read_current = read_sequential_agent_run_composition_preset(
                path,
                preset_id=created.preset_id,
            )
            read_upgraded = read_sequential_agent_run_composition_preset(
                path,
                preset_id=legacy_for_upgrade.preset_id,
            )

        self.assertIsInstance(
            read_historical.document,
            SequentialAgentRunCompositionPresetDocumentV4,
        )
        self.assertEqual(
            read_historical.document.computer_resource_reference,
            COMPUTER_RESOURCE_REFERENCE,
        )
        self.assertEqual(read_current, replaced)
        self.assertEqual(read_current.document.computer_selection_id, _selection("b"))
        self.assertEqual(read_upgraded, upgraded)
        self.assertEqual(read_upgraded.document.computer_selection_id, _selection("c"))
        self.assertEqual(
            [tuple(row) for row in rows],
            [
                (_preset_id("1"), COMPUTER_RESOURCE_REFERENCE, None),
                (_preset_id("2"), None, _selection("b").value),
                (_preset_id("4"), None, _selection("c").value),
            ],
        )


def _document_v4(*, display_name: str) -> SequentialAgentRunCompositionPresetDocumentV4:
    return SequentialAgentRunCompositionPresetDocumentV4(
        **_common_document(display_name=display_name),
        computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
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


def _preset_id(identity: str) -> str:
    return "preset_" + identity * 32


def _revision(identity: str) -> str:
    return "rev_" + identity * 32


if __name__ == "__main__":
    unittest.main()


def _append_snapshot(connection, record, kind):
    SQLiteEventStore(connection).append(
        event_type="kernel.agent_run.sequential_composition_preset." + kind,
        source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=sequential_preset_snapshot_payload(record, command_origin="local.http"),
    )
