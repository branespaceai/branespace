from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)

V4_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v4"
V5_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v5"
COMPUTER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000001"
COMPUTER_SELECTION_ID = "sha256:" + "a" * 64


class SequentialCompositionPresetV5MigrationTests(unittest.TestCase):
    def test_0042_preserves_v4_and_default_without_inventing_a_selection(self) -> None:
        before, through = _migration_sets()
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sequential-preset-v5.sqlite3"
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, before), len(before))
                _insert_preset(
                    connection,
                    identity="1",
                    family=V4_FAMILY,
                    computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
                    computer_selection_id_column=False,
                )
                connection.execute(
                    "INSERT INTO agent_run_sequential_composition_preset_default "
                    "(singleton, preset_id, preset_revision, set_at) VALUES (1, ?, ?, ?)",
                    (_preset_id("1"), _revision("1"), "2026-09-05T10:02:00.000Z"),
                )
                legacy = dict(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_presets"
                    ).fetchone()
                )
                default = dict(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_preset_default"
                    ).fetchone()
                )

                self.assertEqual(run_migrations(connection, through), 1)

                migrated = dict(
                    connection.execute(
                        "SELECT * FROM agent_run_sequential_composition_presets"
                    ).fetchone()
                )
                self.assertEqual(migrated, {**legacy, "computer_selection_id": None})
                self.assertEqual(
                    dict(
                        connection.execute(
                            "SELECT * FROM agent_run_sequential_composition_preset_default"
                        ).fetchone()
                    ),
                    default,
                )
                self.assertEqual(run_migrations(connection, through), 0)
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_0042_enforces_exact_legacy_and_v5_computer_identity_shapes(self) -> None:
        _, through = _migration_sets()
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sequential-preset-v5-constraints.sqlite3"
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, through), len(through))

                _insert_preset(
                    connection,
                    identity="1",
                    family=V4_FAMILY,
                    computer_resource_reference=COMPUTER_RESOURCE_REFERENCE,
                    computer_selection_id=None,
                )
                _insert_preset(
                    connection,
                    identity="2",
                    family=V5_FAMILY,
                    computer_resource_reference=None,
                    computer_selection_id=COMPUTER_SELECTION_ID,
                )

                rejected = (
                    ("3", V4_FAMILY, COMPUTER_RESOURCE_REFERENCE, COMPUTER_SELECTION_ID),
                    ("4", V4_FAMILY, None, None),
                    ("5", V5_FAMILY, COMPUTER_RESOURCE_REFERENCE, COMPUTER_SELECTION_ID),
                    ("6", V5_FAMILY, None, None),
                    ("7", V5_FAMILY, None, "sha256:" + "A" * 64),
                    ("8", V5_FAMILY, None, "sha256:" + "a" * 63),
                )
                for identity, family, resource_reference, selection_id in rejected:
                    with self.subTest(identity=identity), self.assertRaises(sqlite3.IntegrityError):
                        _insert_preset(
                            connection,
                            identity=identity,
                            family=family,
                            computer_resource_reference=resource_reference,
                            computer_selection_id=selection_id,
                        )

                rows = connection.execute(
                    "SELECT family, computer_resource_reference, computer_selection_id "
                    "FROM agent_run_sequential_composition_presets ORDER BY preset_id"
                ).fetchall()

        self.assertEqual(
            [tuple(row) for row in rows],
            [
                (V4_FAMILY, COMPUTER_RESOURCE_REFERENCE, None),
                (V5_FAMILY, None, COMPUTER_SELECTION_ID),
            ],
        )


def _migration_sets():
    migrations = load_migrations()
    index = next(index for index, migration in enumerate(migrations) if migration.version == "0042")
    migration = migrations[index]
    if migration.name != "agent_run_sequential_composition_presets_v5":
        raise AssertionError("migration 0042 has the wrong name")
    return migrations[:index], migrations[: index + 1]


def _insert_preset(
    connection: sqlite3.Connection,
    *,
    identity: str,
    family: str,
    computer_resource_reference: str | None,
    computer_selection_id: str | None = None,
    computer_selection_id_column: bool = True,
) -> None:
    columns = (
        "preset_id, family, display_name, agent_provider_id, "
        "agent_provider_plugin_id, model_provider_id, model_provider_plugin_id, model_id, "
        "memory_mode, memory_plugin_id, memory_recall_provider_id, "
        "memory_observe_provider_id, memory_scope_id, computer_resource_reference, "
        + ("computer_selection_id, " if computer_selection_id_column else "")
        + "image_generation_provider_id, image_generation_provider_plugin_id, "
        "image_generation_model_id, web_search_provider_id, "
        "web_search_provider_plugin_id, web_search_model_id, revision, status, "
        "created_at, updated_at, deleted_at"
    )
    values = [
        _preset_id(identity),
        family,
        f"Preset {identity}",
        "ai.branespace.core.agentic_engine.agent_run",
        "ai.branespace.core.agentic_engine",
        "ai.branespace.provider.openai.default",
        "ai.branespace.provider.openai",
        "gpt-5.6-terra",
        "disabled",
        None,
        None,
        None,
        None,
        computer_resource_reference,
    ]
    if computer_selection_id_column:
        values.append(computer_selection_id)
    values.extend(
        (
            None,
            None,
            None,
            None,
            None,
            None,
            _revision(identity),
            "active",
            "2026-09-05T10:00:00.000Z",
            "2026-09-05T10:00:00.000Z",
            None,
        )
    )
    placeholders = ", ".join("?" for _ in values)
    connection.execute(
        f"INSERT INTO agent_run_sequential_composition_presets ({columns}) VALUES ({placeholders})",
        tuple(values),
    )


def _preset_id(identity: str) -> str:
    return "preset_" + identity * 32


def _revision(identity: str) -> str:
    return "rev_" + identity * 32


if __name__ == "__main__":
    unittest.main()
