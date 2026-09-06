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
