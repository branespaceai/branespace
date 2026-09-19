from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetCommandError,
    create_sequential_agent_run_composition_preset_v5,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_v5,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

PRESET_ID = "preset_11111111111111111111111111111111"
COMPUTER_SELECTION_ID = "sha256:" + "1" * 64
ACTOR_ID = "local.node.operator"


class SequentialAgentRunCompositionPresetPersistenceTests(unittest.TestCase):
    def test_replacing_default_refreshes_its_exact_revision_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_sequential_agent_run_composition_preset_v5(
                home=app_home,
                **document_values("Research", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-23T10:00:00.000Z"),
            )
            set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:01:00.000Z"),
            )
            replaced = replace_sequential_agent_run_composition_preset_v5(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Updated", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:02:00.000Z"),
            )
            replaced_default = list_sequential_agent_run_composition_presets(home=app_home).default
            refreshed = set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:03:00.000Z"),
            )

        self.assertIsNotNone(replaced_default)
        self.assertEqual(replaced_default.preset_revision, replaced.preset.revision)
        self.assertFalse(refreshed.changed)
        self.assertEqual(refreshed.default.preset_revision, replaced.preset.revision)

    def test_bound_memory_profile_default_replace_and_tombstone_are_durable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_sequential_agent_run_composition_preset_v5(
                home=app_home,
                **document_values("Research", memory_mode="bound"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-23T10:00:00.000Z"),
            )
            replaced = replace_sequential_agent_run_composition_preset_v5(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Private research", memory_mode="disabled"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:01:00.000Z"),
            )
            defaulted = set_default_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:02:00.000Z"),
            )
            before_delete = list_sequential_agent_run_composition_presets(home=app_home)
            deleted = delete_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-23T10:03:00.000Z"),
            )
            after_delete = list_sequential_agent_run_composition_presets(home=app_home)
            tombstone = get_sequential_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(created.preset.memory_mode, "bound")
        self.assertEqual(created.preset.memory_scope_id, "research")
        self.assertEqual(replaced.preset.memory_mode, "disabled")
        self.assertIsNone(replaced.preset.memory_plugin_id)
        self.assertEqual(defaulted.default.preset_revision, replaced.preset.revision)
        self.assertEqual(before_delete.default, defaulted.default)
        self.assertEqual(before_delete.presets, (replaced.preset,))
        self.assertEqual(deleted.preset.status, "deleted")
        self.assertEqual(tombstone, deleted.preset)
        self.assertEqual(after_delete.presets, ())
        self.assertIsNone(after_delete.default)
        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
            ),
        )
        self.assertEqual({event.actor_id for event in events}, {ACTOR_ID})
        self.assertEqual(
            {event.payload["command_origin"] for event in events},
            {LOCAL_CLI_COMMAND_ORIGIN},
        )

    def test_memory_cross_product_is_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            invalid = document_values("Invalid", memory_mode="disabled")
            invalid["memory_plugin_id"] = "ai.branespace.memory.default"

            with self.assertRaises(SequentialAgentRunCompositionPresetCommandError):
                create_sequential_agent_run_composition_preset_v5(
                    home=app_home,
                    **invalid,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), ())

    def test_migration_0021_is_discovered_once_with_separate_family_tables(self) -> None:
        migrations = tuple(
            migration for migration in load_migrations() if migration.version == "0021"
        )
        self.assertEqual(len(migrations), 1)
        self.assertEqual(
            migrations[0].name,
            "agent_run_sequential_composition_presets",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

        self.assertIn("agent_run_sequential_composition_presets", tables)
        self.assertIn("agent_run_sequential_composition_preset_default", tables)
        self.assertIn("agent_run_model_only_composition_presets", tables)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def document_values(
    display_name: str,
    *,
    memory_mode: str,
) -> dict[str, object]:
    memory_bound = memory_mode == "bound"
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": "gpt-5.6",
        "memory_mode": memory_mode,
        "memory_plugin_id": ("ai.branespace.memory.default" if memory_bound else None),
        "memory_recall_provider_id": (
            "ai.branespace.memory.default.recall" if memory_bound else None
        ),
        "memory_observe_provider_id": (
            "ai.branespace.memory.default.observe" if memory_bound else None
        ),
        "memory_scope_id": "research" if memory_bound else None,
        "computer_selection_id": ComputerSelectionId(COMPUTER_SELECTION_ID),
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }


def clock(timestamp: str):
    value = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    return lambda: value


if __name__ == "__main__":
    unittest.main()
