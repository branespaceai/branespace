"""0050 preserves turn history and attachments while adding two exact profiles."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agent_tools.authority import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from tests.system.substrate.persistence import test_database_migrations as fixtures
from tests.system.substrate.persistence.test_function_tool_session_migration import schema

TABLES = (
    "conversation_agent_turns",
    "conversation_agent_turn_attachments",
    "events",
    "branes",
    "relations",
    "relation_participants",
    "relation_adjacency",
    "scoped_permission_grants",
)


def snapshot(connection):
    return {
        name: tuple(
            tuple(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY rowid")
        )
        for name in TABLES
    }


class FunctionToolTurnMigrationTests(unittest.TestCase):
    def test_populated_upgrade_preserves_rows_rollback_foreign_keys_and_profile_constraints(self):
        _Fixtures = fixtures.DatabaseMigrationTests
        migrations = tuple(item for item in load_migrations() if item.version <= "0050")
        before, migration = migrations[:-1], migrations[-1]
        self.assertEqual(migration.version, "0050")
        with (
            TemporaryDirectory() as directory,
            closing(connect_database(Path(directory) / "upgrade.sqlite3")) as connection,
        ):
            run_migrations(connection, before)
            for identity, profile in (
                (1000, "agent.run.sequential.conversation_tools_trusted_host.v4"),
                (1100, "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"),
                (1200, "agent.run.sequential.trusted_host.v1"),
            ):
                _Fixtures._insert_conversation_turn_fixture(
                    connection,
                    identity_base=identity,
                    command_origin="local.cli",
                    execution_profile=profile,
                    web_presenter_session_id=None,
                )
            connection.execute(
                """UPDATE conversation_agent_turns SET state = 'outcome_unknown', revision = 3,
                   claimed_generation_id = ?, started_at = created_at, terminal_at = created_at
                   WHERE turn_id = ?""",
                (_Fixtures._migration_fixture_id(1300), _Fixtures._migration_fixture_id(1202)),
            )
            add_attachment(connection)
            connection.commit()
            preserved, old_schema, ledger = (
                snapshot(connection),
                schema(connection),
                applied_migrations(connection),
            )
            broken = replace(
                migration, sql=migration.sql + "\nSELECT * FROM missing_turn_migration_fixture;\n"
            )
            with self.assertRaises(MigrationError):
                run_migrations(connection, (*before, broken))
            self.assertEqual(snapshot(connection), preserved)
            self.assertEqual(schema(connection), old_schema)
            self.assertEqual(applied_migrations(connection), ledger)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(run_migrations(connection, migrations), 1)
            self.assertEqual(snapshot(connection), preserved)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            changed = {row[1] for row in schema(connection) if row not in old_schema}
            self.assertEqual(
                changed,
                {
                    "conversation_agent_turns",
                    "conversation_agent_turns_web_presenter_cross_product_insert",
                },
            )
            self.assertEqual(run_migrations(connection, migrations), 0)
            for index, profile in enumerate(
                (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
            ):
                for offset, origin, presenter in (
                    (0, "local.cli", None),
                    (10, "local.http", _Fixtures._migration_fixture_id(2000 + index)),
                ):
                    _Fixtures._insert_conversation_turn_fixture(
                        connection,
                        identity_base=3000 + index * 100 + offset,
                        command_origin=origin,
                        execution_profile=profile,
                        web_presenter_session_id=presenter,
                    )
                connection.commit()
                for origin, presenter in (
                    ("local.http", None),
                    ("local.cli", _Fixtures._migration_fixture_id(2200)),
                ):
                    connection.execute("SAVEPOINT invalid_turn")
                    try:
                        with self.assertRaises(sqlite3.IntegrityError):
                            _Fixtures._insert_conversation_turn_fixture(
                                connection,
                                identity_base=4000,
                                command_origin=origin,
                                execution_profile=profile,
                                web_presenter_session_id=presenter,
                            )
                    finally:
                        connection.execute("ROLLBACK TO invalid_turn")
                        connection.execute("RELEASE invalid_turn")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                connection.execute(
                    "UPDATE conversation_agent_turns SET execution_profile = ? WHERE turn_id = ?",
                    (FUNCTION_TOOLS_PROFILE, _Fixtures._migration_fixture_id(1002)),
                )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                connection.execute(
                    "UPDATE conversation_agent_turns SET web_presenter_session_id = ? WHERE turn_id = ?",
                    (_Fixtures._migration_fixture_id(5000), _Fixtures._migration_fixture_id(3012)),
                )
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


def add_attachment(connection):
    ids = fixtures.DatabaseMigrationTests._migration_fixture_id
    for identity, kind in ((1400, "core.artifact"), (1401, "core.artifact.version")):
        connection.execute(
            "INSERT INTO branes (id, brane_type, source_event_id) VALUES (?, ?, ?)",
            (ids(identity), kind, ids(1100)),
        )
    SQLiteRelationStore(connection).create_relation(
        relation_id=ids(1402),
        relation_type="core.conversation.turn.input_artifact_version",
        source_event_id=ids(1100),
        participants=(
            RelationParticipant(
                role="turn", target_type=RelationTargetType.BRANE, target_id=ids(1102), position=1
            ),
            RelationParticipant(
                role="artifact_version",
                target_type=RelationTargetType.BRANE,
                target_id=ids(1401),
                position=2,
            ),
        ),
    )
    connection.execute(
        """INSERT INTO conversation_agent_turn_attachments
        (turn_id, position, relation_id, artifact_id, artifact_version_id, content_object_id,
         display_name, media_type, size_bytes, egress_confirmed)
         VALUES (?, 1, ?, ?, ?, ?, 'existing.png', 'image/png', 512, 1)""",
        (ids(1102), ids(1402), ids(1400), ids(1401), "b" * 64),
    )
