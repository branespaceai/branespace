from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetCommandError,
    create_agent_run_composition_preset,
    delete_agent_run_composition_preset,
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
    replace_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.composition_presets import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)

PRESET_ID = "preset_11111111111111111111111111111111"
REVISION_1 = "rev_11111111111111111111111111111111"
ACTOR_ID = "local.node.operator"


class AgentRunCompositionPresetPersistenceTests(unittest.TestCase):
    def test_model_preset_and_its_latest_event_share_one_read_and_preserve_orphans(self):
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            model_preset_visit,
        )

        class UnavailableAdapter:
            __module__ = "unloaded_brane_test_adapter"

        self.assertIsNone(model_preset_visit(UnavailableAdapter(), PRESET_ID, "sqlite"))
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            create_agent_run_composition_preset(
                home=home,
                **document_values("Starter"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: PRESET_ID,
            )
            with closing(connect_database(database_path(home))) as connection:
                store = SQLiteAgentRunCompositionPresetStore(connection)
                expected = store.get(PRESET_ID), store.latest_event(PRESET_ID)
                statements = []
                connection.set_trace_callback(statements.append)
                self.assertEqual(store.get_with_latest_event(PRESET_ID), expected)
                self.assertEqual(len(statements), 1)
                connection.set_trace_callback(None)
                connection.execute(
                    "DELETE FROM agent_run_model_only_composition_presets WHERE preset_id=?",
                    (PRESET_ID,),
                )
                self.assertEqual(store.get_with_latest_event(PRESET_ID), (None, expected[1]))
                with patch.object(store, "get", return_value=expected[0]) as get:
                    self.assertEqual(store.get_with_latest_event(PRESET_ID), expected)
                get.assert_called_once_with(PRESET_ID)

    def test_acknowledged_native_write_survives_owned_close_failure(self):
        from branespace.app.runtime.storage import selection
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            selected = selection.select_core_storage(app_home)

            def close_then_fail():
                selected.close()
                raise CoreStorageUnavailable("private cleanup detail")

            close = Mock(side_effect=close_then_fail)
            failing = replace(selected, _services=replace(selected._services, close=close))
            with (
                patch.object(selection, "select_core_storage", return_value=failing),
                self.assertLogs(
                    "branespace.app.runtime.storage.selection", level="WARNING"
                ) as logs,
            ):
                result = create_agent_run_composition_preset(
                    home=app_home,
                    **document_values("Acknowledged local write"),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=ACTOR_ID,
                    preset_id_factory=lambda: PRESET_ID,
                )
            close.assert_called_once_with()
            self.assertEqual(result.preset.preset_id, PRESET_ID)
            self.assertNotIn("private", " ".join(logs.output))
            current = get_agent_run_composition_preset(home=app_home, preset_id=PRESET_ID)
            self.assertEqual(current.revision, result.preset.revision)

    def test_setting_replaced_default_refreshes_its_exact_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_agent_run_composition_preset(
                home=app_home,
                **document_values("Local starter", model_id="llama3.2"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-20T10:00:00.000Z"),
            )
            set_default_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:01:00.000Z"),
            )
            replaced = replace_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Local default", model_id="qwen3:8b"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:02:00.000Z"),
            )
            refreshed = set_default_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:03:00.000Z"),
            )

        self.assertTrue(refreshed.changed)
        self.assertEqual(refreshed.default.preset_revision, replaced.preset.revision)

    def test_family_specific_event_projection_default_and_tombstone_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_agent_run_composition_preset(
                home=app_home,
                **document_values("Local starter", model_id="llama3.2"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                preset_id_factory=lambda: PRESET_ID,
                clock=clock("2026-08-20T10:00:00.000Z"),
            )
            replaced = replace_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                **document_values("Local default", model_id="qwen3:8b"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:01:00.000Z"),
            )
            defaulted = set_default_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:02:00.000Z"),
            )
            before_delete = list_agent_run_composition_presets(home=app_home)
            deleted = delete_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=replaced.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=ACTOR_ID,
                clock=clock("2026-08-20T10:03:00.000Z"),
            )
            after_delete = list_agent_run_composition_presets(home=app_home)
            tombstone = get_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = preset_events(connection)
                idempotency_count = connection.execute(
                    "SELECT count(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertTrue(created.changed)
        self.assertTrue(replaced.changed)
        self.assertEqual(replaced.preset.display_name, "Local default")
        self.assertEqual(replaced.preset.model_id, "qwen3:8b")
        self.assertTrue(defaulted.changed)
        self.assertEqual(defaulted.default.preset_id, PRESET_ID)
        self.assertEqual(defaulted.default.preset_revision, replaced.preset.revision)
        self.assertEqual(before_delete.default, defaulted.default)
        self.assertEqual(before_delete.presets, (replaced.preset,))
        self.assertTrue(deleted.changed)
        self.assertEqual(deleted.preset.status, "deleted")
        self.assertEqual(after_delete.presets, ())
        self.assertIsNone(after_delete.default)
        self.assertEqual(tombstone, deleted.preset)
        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
                AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
                AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
            ),
        )
        self.assertEqual({event.actor_id for event in events}, {ACTOR_ID})
        self.assertEqual({event.payload["command_origin"] for event in events}, {"local.cli"})
        self.assertEqual(idempotency_count, 0)

    def test_deleted_identity_cannot_be_reused(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            created = create_agent_run_composition_preset(
                home=app_home,
                **document_values("Starter"),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: PRESET_ID,
            )
            delete_agent_run_composition_preset(
                home=app_home,
                preset_id=PRESET_ID,
                expected_revision=created.preset.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            with self.assertRaises(AgentRunCompositionPresetCommandError):
                create_agent_run_composition_preset(
                    home=app_home,
                    **document_values("Starter"),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    preset_id_factory=lambda: PRESET_ID,
                )

            with closing(connect_database(database_path(app_home))) as connection:
                events = preset_events(connection)

        self.assertEqual(len(events), 2)

    def test_event_append_rolls_back_when_projection_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                real_store = SQLiteAgentRunCompositionPresetStore(connection)
                before = SQLiteEventStore(connection).list_events()
                service = AgentRunCompositionPresetService(
                    presets=_FailingCreateStore(real_store),
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                    revision_factory=lambda: REVISION_1,
                )

                with self.assertRaisesRegex(RuntimeError, "projection failed"):
                    service.create(
                        preset_id=PRESET_ID,
                        document=AgentRunCompositionPresetDocument(**document_values("Starter")),
                        timestamp="2026-08-20T10:00:00.000Z",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id=ACTOR_ID,
                    )

                self.assertIsNone(real_store.get(PRESET_ID))
                self.assertEqual(SQLiteEventStore(connection).list_events(), before)
                self.assertFalse(connection.in_transaction)

    def test_migration_is_discovered_once_with_family_specific_tables(self) -> None:
        migrations = tuple(
            migration for migration in load_migrations() if migration.name == "agent_configuration"
        )
        self.assertEqual(len(migrations), 1)
        self.assertEqual(migrations[0].name, "agent_configuration")

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

        self.assertIn("agent_run_model_only_composition_presets", tables)
        self.assertIn("agent_run_model_only_composition_preset_default", tables)
        self.assertNotIn("profiles", tables)


class _FailingCreateStore:
    def __init__(self, delegate: SQLiteAgentRunCompositionPresetStore) -> None:
        self._delegate = delegate

    def get(self, preset_id: str):
        return self._delegate.get(preset_id)

    def create(self, **_kwargs):
        raise RuntimeError("projection failed")


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def preset_events(connection):
    return tuple(
        event
        for event in SQLiteEventStore(connection).list_events()
        if event.source == AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    )


def document_values(display_name: str, *, model_id: str = "llama3.2") -> dict[str, str]:
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.agent.single_move.default",
        "agent_provider_plugin_id": "ai.branespace.agent.single_move",
        "model_provider_id": "ai.branespace.provider.ollama.default",
        "model_provider_plugin_id": "ai.branespace.provider.ollama",
        "model_id": model_id,
    }


def clock(timestamp: str):
    value = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    return lambda: value


if __name__ == "__main__":
    unittest.main()
