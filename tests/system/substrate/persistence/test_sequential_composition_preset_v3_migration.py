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
from tests.system.substrate.persistence import test_database_migrations as migration_fixtures

V1_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v1"
V2_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v2"
V3_FAMILY = "agent.run.composition_preset.sequential_trusted_host.v3"
TOOLS_V3 = "agent.run.sequential.conversation_tools_trusted_host.v3"
CONTEXTUAL_TOOLS_V3 = "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
TOOLS_V4 = "agent.run.sequential.conversation_tools_trusted_host.v4"
CONTEXTUAL_TOOLS_V4 = "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"
CONVERSATION_SCHEMA_V1 = "agent.run.request.sequential_conversation.v1"
CONTEXTUAL_SCHEMA_V1 = "agent.run.request.sequential_conversation_contextual.v1"
CONVERSATION_SCHEMA_V2 = "agent.run.request.sequential_conversation.v2"
CONTEXTUAL_SCHEMA_V2 = "agent.run.request.sequential_conversation_contextual.v2"


class SequentialCompositionPresetV3MigrationTests(unittest.TestCase):
    def test_0037_preserves_history_and_adds_only_v3_family_v4_profile_pairs(
        self,
    ) -> None:
        before, through = _migration_sets()
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "sequential-preset-v3.sqlite3"
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(run_migrations(connection, before), len(before))

                _insert_preset(connection, identity="1", family=V1_FAMILY, tools=False)
                _insert_preset(connection, identity="2", family=V2_FAMILY, tools=True)
                connection.execute(
                    "INSERT INTO agent_run_sequential_composition_preset_default "
                    "(singleton, preset_id, preset_revision, set_at) VALUES (1, ?, ?, ?)",
                    (_preset_id("2"), _revision("2"), "2026-08-30T10:02:00.000Z"),
                )

                challenge_id = (
                    migration_fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
                        connection,
                        identity_base=5000,
                        execution_profile=TOOLS_V3,
                        request_schema_id=CONVERSATION_SCHEMA_V1,
                    )
                )
                migration_fixtures.DatabaseMigrationTests._insert_sequential_delegation_fixture(
                    connection,
                    identity_base=5100,
                    execution_profile=CONTEXTUAL_TOOLS_V3,
                )
                operation_id = (
                    migration_fixtures.DatabaseMigrationTests._insert_sequential_operation_fixture(
                        connection,
                        identity_base=5100,
                        physical_resource_digit="3",
                    )
                )
                migration_fixtures.DatabaseMigrationTests._insert_conversation_turn_fixture(
                    connection,
                    identity_base=5200,
                    command_origin="local.http",
                    execution_profile=TOOLS_V3,
                    web_presenter_session_id=(
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5209)
                    ),
                )

                preserved = {
                    "presets": _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id",
                    ),
                    "default": _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_composition_preset_default",
                    ),
                    "challenge": _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_supervised_challenges "
                        "WHERE challenge_id = ?",
                        (challenge_id,),
                    ),
                    "delegation": _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_delegations WHERE delegation_id = ?",
                        (migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5100),),
                    ),
                    "job": _rows(
                        connection,
                        "SELECT * FROM jobs WHERE id = ?",
                        (migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5103),),
                    ),
                    "run": _rows(
                        connection,
                        "SELECT * FROM runs WHERE id = ?",
                        (migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5104),),
                    ),
                    "move": _rows(
                        connection,
                        "SELECT * FROM moves WHERE id = ?",
                        (migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5111),),
                    ),
                    "operation": _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_computer_operations "
                        "WHERE operation_id = ?",
                        (operation_id,),
                    ),
                    "turn": _rows(
                        connection,
                        "SELECT * FROM conversation_agent_turns WHERE turn_id = ?",
                        (migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5202),),
                    ),
                }

                self.assertEqual(run_migrations(connection, through), 1)

                self.assertEqual(
                    _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_composition_presets ORDER BY preset_id",
                    ),
                    preserved["presets"],
                )
                self.assertEqual(
                    _rows(
                        connection,
                        "SELECT * FROM agent_run_sequential_composition_preset_default",
                    ),
                    preserved["default"],
                )
                for name, table, key, value in (
                    (
                        "challenge",
                        "agent_run_sequential_supervised_challenges",
                        "challenge_id",
                        challenge_id,
                    ),
                    (
                        "delegation",
                        "agent_run_sequential_delegations",
                        "delegation_id",
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5100),
                    ),
                    (
                        "job",
                        "jobs",
                        "id",
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5103),
                    ),
                    (
                        "run",
                        "runs",
                        "id",
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5104),
                    ),
                    (
                        "move",
                        "moves",
                        "id",
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5111),
                    ),
                    (
                        "operation",
                        "agent_run_sequential_computer_operations",
                        "operation_id",
                        operation_id,
                    ),
                    (
                        "turn",
                        "conversation_agent_turns",
                        "turn_id",
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5202),
                    ),
                ):
                    with self.subTest(preserved=name):
                        self.assertEqual(
                            _rows(
                                connection,
                                f"SELECT * FROM {table} WHERE {key} = ?",
                                (value,),
                            ),
                            preserved[name],
                        )

                _insert_preset(connection, identity="3", family=V3_FAMILY, tools=True)
                with self.assertRaises(sqlite3.IntegrityError):
                    _insert_preset(
                        connection,
                        identity="4",
                        family="agent.run.composition_preset.sequential_trusted_host.v4",
                        tools=True,
                    )

                for identity_base, execution_profile, request_schema_id in (
                    (5300, TOOLS_V4, CONVERSATION_SCHEMA_V2),
                    (5310, CONTEXTUAL_TOOLS_V4, CONTEXTUAL_SCHEMA_V2),
                ):
                    with self.subTest(admitted_profile=execution_profile):
                        migration_fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                for identity_base, execution_profile in (
                    (5400, TOOLS_V4),
                    (5410, CONTEXTUAL_TOOLS_V4),
                ):
                    with self.subTest(admitted_delegation=execution_profile):
                        migration_fixtures.DatabaseMigrationTests._insert_sequential_delegation_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                        )

                migration_fixtures.DatabaseMigrationTests._insert_conversation_turn_fixture(
                    connection,
                    identity_base=5500,
                    command_origin="local.http",
                    execution_profile=TOOLS_V4,
                    web_presenter_session_id=(
                        migration_fixtures.DatabaseMigrationTests._migration_fixture_id(5509)
                    ),
                )

                for identity_base, execution_profile, request_schema_id in (
                    (5600, TOOLS_V4, CONVERSATION_SCHEMA_V1),
                    (5610, TOOLS_V4, CONTEXTUAL_SCHEMA_V2),
                    (5620, CONTEXTUAL_TOOLS_V4, CONTEXTUAL_SCHEMA_V1),
                    (5630, CONTEXTUAL_TOOLS_V4, CONVERSATION_SCHEMA_V2),
                ):
                    with (
                        self.subTest(rejected_profile=execution_profile),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        migration_fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
                            connection,
                            identity_base=identity_base,
                            execution_profile=execution_profile,
                            request_schema_id=request_schema_id,
                        )

                self.assertEqual(
                    connection.execute(
                        "SELECT name FROM sqlite_master "
                        "WHERE name LIKE 'migration_0037_%' OR name LIKE '%_v37' "
                        "OR name LIKE '%_v0037'"
                    ).fetchall(),
                    [],
                )
                self.assertIsNotNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' "
                        "AND name = 'plugin_domain_record_current'"
                    ).fetchone()
                )
                self.assertEqual(run_migrations(connection, through), 0)
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


def _migration_sets():
    migrations = load_migrations()
    index = next(index for index, migration in enumerate(migrations) if migration.version == "0037")
    migration = migrations[index]
    if migration.name != "conversation_native_tool_sequential_profiles_v4":
        raise AssertionError("migration 0037 has the wrong name")
    return migrations[:index], migrations[: index + 1]


def _insert_preset(
    connection: sqlite3.Connection,
    *,
    identity: str,
    family: str,
    tools: bool,
) -> None:
    tool_values = (
        (
            "ai.branespace.provider.openai.image_generation",
            "ai.branespace.provider.openai",
            "gpt-image-1",
            "ai.branespace.provider.openai.web_search",
            "ai.branespace.provider.openai",
            "gpt-5.6-terra",
        )
        if tools
        else (None,) * 6
    )
    connection.execute(
        """
        INSERT INTO agent_run_sequential_composition_presets (
            preset_id, family, display_name, agent_provider_id,
            agent_provider_plugin_id, model_provider_id,
            model_provider_plugin_id, model_id, memory_mode, memory_plugin_id,
            memory_recall_provider_id, memory_observe_provider_id, memory_scope_id,
            computer_resource_reference, image_generation_provider_id,
            image_generation_provider_plugin_id, image_generation_model_id,
            web_search_provider_id, web_search_provider_plugin_id,
            web_search_model_id, revision, status, created_at, updated_at, deleted_at
        ) VALUES (
            ?, ?, ?, 'ai.branespace.core.agentic_engine.agent_run',
            'ai.branespace.core.agentic_engine',
            'ai.branespace.provider.openai.default', 'ai.branespace.provider.openai',
            'gpt-5.6-terra', 'disabled', NULL, NULL, NULL, NULL,
            '00000000-0000-4000-8000-000000000001', ?, ?, ?, ?, ?, ?, ?, 'active',
            '2026-08-30T10:00:00.000Z', '2026-08-30T10:00:00.000Z', NULL
        )
        """,
        (
            _preset_id(identity),
            family,
            f"Preset {identity}",
            *tool_values,
            _revision(identity),
        ),
    )


def _rows(
    connection: sqlite3.Connection,
    query: str,
    values: tuple[object, ...] = (),
) -> tuple[tuple[object, ...], ...]:
    return tuple(tuple(row) for row in connection.execute(query, values))


def _preset_id(identity: str) -> str:
    return "preset_" + identity * 32


def _revision(identity: str) -> str:
    return "rev_" + identity * 32


if __name__ == "__main__":
    unittest.main()
