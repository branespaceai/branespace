from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_snapshot_payload,
)
from tests.integration.agents.function_tools.profiles import test_saved_presets as fixture
from tests.system.substrate.persistence.test_sequential_composition_preset_v5_migration import (
    COMPUTER_RESOURCE_REFERENCE,
    COMPUTER_SELECTION_ID,
    V4_FAMILY,
    V5_FAMILY,
    _insert_preset,
    _preset_id,
    _revision,
)


class FunctionToolPresetMigrationTests(unittest.TestCase):
    def test_0046_preserves_canonical_text_intent_events_and_legacy_default(self):
        migrations = tuple(item for item in load_migrations() if item.version <= "0046")
        before = tuple(item for item in migrations if item.version < "0046")
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "migration.sqlite3")) as connection,
        ):
            run_migrations(connection, before)
            record = SequentialAgentRunCompositionPresetRecord(
                preset_id=fixture.PRESET,
                revision=_revision("1"),
                document=fixture.document(empty=True),
                status="active",
                created_at=fixture.TIME,
                updated_at=fixture.TIME,
                deleted_at=None,
            )
            payload = sequential_preset_snapshot_payload(record, command_origin="local.http")
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(agent_run_sequential_composition_presets)"
                )
            }
            values = {key: value for key, value in payload.items() if key in columns}
            connection.execute(
                "INSERT INTO agent_run_sequential_composition_presets ("
                + ", ".join(values)
                + ") VALUES ("
                + ", ".join("?" for _ in values)
                + ")",
                tuple(values.values()),
            )
            events = SQLiteEventStore(connection)
            events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            _insert_preset(
                connection,
                identity="2",
                family=V5_FAMILY,
                computer_resource_reference=None,
                computer_selection_id=COMPUTER_SELECTION_ID,
            )
            connection.execute(
                "INSERT INTO agent_run_sequential_composition_preset_default "
                "(singleton, preset_id, preset_revision, set_at) VALUES (1, ?, ?, ?)",
                (_preset_id("2"), _revision("2"), fixture.TIME),
            )
            old_events = events.list_events()
            rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                )
            ]
            default = tuple(
                connection.execute(
                    "SELECT * FROM agent_run_sequential_composition_preset_default"
                ).fetchone()
            )
            self.assertEqual(run_migrations(connection, migrations), 1)
            self.assertEqual(
                [
                    dict(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                    )
                ],
                [
                    rows[0] | {"function_tool_execution_profile": fixture.FUNCTION_TOOLS_PROFILE},
                    rows[1] | {"function_tool_execution_profile": None},
                ],
            )
            self.assertEqual(
                SQLiteSequentialAgentRunCompositionPresetStore(connection).get(fixture.PRESET),
                record,
            )
            self.assertEqual(events.list_events(), old_events)
            self.assertEqual(
                tuple(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_preset_default"
                    ).fetchone()
                ),
                default,
            )
            self.assertEqual(run_migrations(connection, migrations), 0)
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_0045_preserves_old_rows_stable_selection_and_default_without_selecting_tools(self):
        migrations = load_migrations()
        before = tuple(item for item in migrations if item.version < "0045")
        through = tuple(item for item in migrations if item.version <= "0045")
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "migration.sqlite3")) as connection,
        ):
            run_migrations(connection, before)
            _insert_preset(
                connection,
                identity="1",
                family=V4_FAMILY,
                computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
            )
            _insert_preset(
                connection,
                identity="2",
                family=V5_FAMILY,
                computer_resource_reference=None,
                computer_selection_id=COMPUTER_SELECTION_ID,
            )
            connection.execute(
                "INSERT INTO agent_run_sequential_composition_preset_default "
                "(singleton, preset_id, preset_revision, set_at) VALUES (1, ?, ?, ?)",
                (_preset_id("2"), _revision("2"), "2026-09-05T10:02:00.000Z"),
            )
            rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                )
            ]
            default = tuple(
                connection.execute(
                    "SELECT * FROM agent_run_sequential_composition_preset_default"
                ).fetchone()
            )
            self.assertEqual(run_migrations(connection, through), 1)
            self.assertEqual(
                [
                    dict(row)
                    for row in connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                    )
                ],
                [row | {"function_tool_binding_set_digest": None} for row in rows],
            )
            self.assertEqual(
                tuple(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_preset_default"
                    ).fetchone()
                ),
                default,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT * FROM agent_run_function_tool_preset_bindings"
                ).fetchall(),
                [],
            )
            self.assertEqual(run_migrations(connection, through), 0)
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
