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

V1_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v1"
V2_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v2"
COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"

_PRESERVED_COLUMNS = """
    preset_id,
    display_name,
    agent_provider_id,
    agent_provider_plugin_id,
    model_provider_id,
    model_provider_plugin_id,
    model_id,
    memory_mode,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    computer_resource_reference,
    revision,
    status,
    created_at,
    updated_at,
    deleted_at
"""


class SequentialCompositionPresetV2MigrationTests(unittest.TestCase):
    def test_upgrade_preserves_v1_rows_and_the_single_default_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sequential-preset-v2-upgrade.sqlite3"
            before, through = _migration_sets()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, before), len(before))
                _insert_pre_0033_preset(connection, identity="1", status="active")
                _insert_pre_0033_preset(connection, identity="2", status="deleted")
                connection.execute(
                    """
                    INSERT INTO agent_run_sequential_composition_preset_default (
                        singleton, preset_id, preset_revision, set_at
                    )
                    VALUES (1, ?, ?, ?)
                    """,
                    (_preset_id("1"), _revision("1"), "2026-08-29T10:01:00.000Z"),
                )
                preserved_rows = tuple(
                    tuple(row)
                    for row in connection.execute(
                        f"SELECT {_PRESERVED_COLUMNS} "
                        "FROM agent_run_sequential_composition_presets "
                        "ORDER BY preset_id"
                    )
                )
                preserved_default = tuple(
                    connection.execute(
                        "SELECT singleton, preset_id, preset_revision, set_at "
                        "FROM agent_run_sequential_composition_preset_default"
                    ).fetchone()
                )

                self.assertEqual(run_migrations(connection, through), 1)

                upgraded_rows = tuple(
                    tuple(row)
                    for row in connection.execute(
                        f"SELECT {_PRESERVED_COLUMNS} "
                        "FROM agent_run_sequential_composition_presets "
                        "ORDER BY preset_id"
                    )
                )
                family_rows = tuple(
                    tuple(row)
                    for row in connection.execute(
                        """
                        SELECT
                            family,
                            image_generation_provider_id,
                            image_generation_provider_plugin_id,
                            image_generation_model_id,
                            web_search_provider_id,
                            web_search_provider_plugin_id,
                            web_search_model_id
                        FROM agent_run_sequential_composition_presets
                        ORDER BY preset_id
                        """
                    )
                )
                upgraded_default = tuple(
                    connection.execute(
                        "SELECT singleton, preset_id, preset_revision, set_at "
                        "FROM agent_run_sequential_composition_preset_default"
                    ).fetchone()
                )

                self.assertEqual(upgraded_rows, preserved_rows)
                self.assertEqual(
                    family_rows,
                    ((V1_FAMILY, None, None, None, None, None, None),) * 2,
                )
                self.assertEqual(upgraded_default, preserved_default)
                self.assertEqual(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE name LIKE 'migration_0033_%'"
                    ).fetchall(),
                    [],
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_v2_family_and_exact_tool_triples_are_closed_in_sql(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sequential-preset-v2-constraints.sqlite3"
            before, through = _migration_sets()
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, before), len(before))
                self.assertEqual(run_migrations(connection, through), 1)

                _insert_post_0033_preset(connection, identity="1", family=V2_FAMILY)
                _insert_post_0033_preset(
                    connection,
                    identity="2",
                    family=V2_FAMILY,
                    image_generation_provider_id="ai.branespace.provider.openai.image",
                    image_generation_provider_plugin_id="ai.branespace.provider.openai",
                    image_generation_model_id="gpt-image-1",
                    web_search_provider_id="ai.branespace.provider.openai.web_search",
                    web_search_provider_plugin_id="ai.branespace.provider.openai",
                    web_search_model_id="gpt-5.6-search",
                )

                rejected = (
                    {
                        "identity": "3",
                        "family": "agent.run.composition_preset.sequential_trusted_host.v3",
                    },
                    {
                        "identity": "4",
                        "family": V1_FAMILY,
                        "image_generation_provider_id": ("ai.branespace.provider.openai.image"),
                        "image_generation_provider_plugin_id": ("ai.branespace.provider.openai"),
                        "image_generation_model_id": "gpt-image-1",
                    },
                    {
                        "identity": "5",
                        "family": V2_FAMILY,
                        "image_generation_provider_id": ("ai.branespace.provider.openai.image"),
                    },
                    {
                        "identity": "6",
                        "family": V2_FAMILY,
                        "web_search_provider_id": ("ai.branespace.provider.openai.web_search"),
                        "web_search_provider_plugin_id": ("ai.branespace.provider.openai"),
                    },
                )
                for values in rejected:
                    with self.subTest(values=values), self.assertRaises(sqlite3.IntegrityError):
                        _insert_post_0033_preset(connection, **values)

                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM agent_run_sequential_composition_presets"
                    ).fetchone()[0],
                    2,
                )
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


def _migration_sets():
    migrations = load_migrations()
    index = next(index for index, migration in enumerate(migrations) if migration.version == "0033")
    migration = migrations[index]
    if migration.name != "agent_run_sequential_composition_presets_v2":
        raise AssertionError("migration 0033 has the wrong name")
    return migrations[:index], migrations[: index + 1]


def _insert_pre_0033_preset(
    connection: sqlite3.Connection,
    *,
    identity: str,
    status: str,
) -> None:
    deleted_at = "2026-08-29T10:02:00.000Z" if status == "deleted" else None
    connection.execute(
        f"""
        INSERT INTO agent_run_sequential_composition_presets ({_PRESERVED_COLUMNS})
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            _preset_id(identity),
            f"Preset {identity}",
            "ai.branespace.core.agentic_engine.agent_run",
            "ai.branespace.core.agentic_engine",
            "ai.branespace.provider.openai.default",
            "ai.branespace.provider.openai",
            "gpt-5.6",
            "disabled",
            None,
            None,
            None,
            None,
            COMPUTER_RESOURCE,
            _revision(identity),
            status,
            "2026-08-29T10:00:00.000Z",
            "2026-08-29T10:02:00.000Z" if status == "deleted" else "2026-08-29T10:00:00.000Z",
            deleted_at,
        ),
    )


def _insert_post_0033_preset(
    connection: sqlite3.Connection,
    *,
    identity: str,
    family: str,
    image_generation_provider_id: str | None = None,
    image_generation_provider_plugin_id: str | None = None,
    image_generation_model_id: str | None = None,
    web_search_provider_id: str | None = None,
    web_search_provider_plugin_id: str | None = None,
    web_search_model_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO agent_run_sequential_composition_presets (
            preset_id,
            family,
            display_name,
            agent_provider_id,
            agent_provider_plugin_id,
            model_provider_id,
            model_provider_plugin_id,
            model_id,
            memory_mode,
            memory_plugin_id,
            memory_recall_provider_id,
            memory_observe_provider_id,
            memory_scope_id,
            computer_resource_reference,
            image_generation_provider_id,
            image_generation_provider_plugin_id,
            image_generation_model_id,
            web_search_provider_id,
            web_search_provider_plugin_id,
            web_search_model_id,
            revision,
            status,
            created_at,
            updated_at,
            deleted_at
        )
        VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, 'disabled', NULL, NULL, NULL, NULL, ?,
            ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL
        )
        """,
        (
            _preset_id(identity),
            family,
            f"Preset {identity}",
            "ai.branespace.core.agentic_engine.agent_run",
            "ai.branespace.core.agentic_engine",
            "ai.branespace.provider.openai.default",
            "ai.branespace.provider.openai",
            "gpt-5.6",
            COMPUTER_RESOURCE,
            image_generation_provider_id,
            image_generation_provider_plugin_id,
            image_generation_model_id,
            web_search_provider_id,
            web_search_provider_plugin_id,
            web_search_model_id,
            _revision(identity),
            "2026-08-29T10:00:00.000Z",
            "2026-08-29T10:00:00.000Z",
        ),
    )


def _preset_id(identity: str) -> str:
    return f"preset_{identity * 32}"


def _revision(identity: str) -> str:
    return f"rev_{identity * 32}"


if __name__ == "__main__":
    unittest.main()
