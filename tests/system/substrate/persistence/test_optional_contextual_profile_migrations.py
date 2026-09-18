"""Optional attachments add a new identity without rewriting existing authority."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    migration_compatibility_problem,
    run_migrations,
)
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import document
from tests.system.substrate.persistence import test_database_migrations as fixtures
from tests.system.substrate.persistence.test_function_tool_session_migration import schema
from tests.system.substrate.persistence.test_function_tool_turn_migration import add_attachment

OLD = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1"
NEW = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2"
TEXT = "agent.run.sequential.conversation_function_tools_trusted_host.v1"
REQUEST_OLD = "agent.run.request.sequential_conversation_contextual.v3"
REQUEST_NEW = "agent.run.request.sequential_conversation_contextual.v4"


def migrations():
    all_migrations = load_migrations()
    base = tuple(item for item in all_migrations if item.version <= "0057")
    candidates = tuple(item for item in all_migrations if "0058" <= item.version <= "0061")
    assert len(candidates) == 4, candidates
    return base, candidates


def snapshot(connection):
    names = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name != 'kernel_migrations' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    return {
        name: tuple(
            tuple(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')
        )
        for name in names
    }


def populate(connection):
    for ordinal, profile in enumerate((TEXT, OLD), 1):
        SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
            preset_id="preset_" + str(ordinal) * 32,
            revision="rev_" + str(ordinal) * 32,
            document=document(execution_profile=profile),
            timestamp="2026-09-06T12:00:00.000Z",
        )
    connection.execute(
        "INSERT INTO agent_run_sequential_composition_preset_default VALUES (1, ?, ?, ?)",
        ("preset_" + "1" * 32, "rev_" + "1" * 32, "2026-09-06T12:00:00.000Z"),
    )
    for identity, profile in ((1000, TEXT), (1100, OLD)):
        fixtures.DatabaseMigrationTests._insert_conversation_turn_fixture(
            connection,
            identity_base=identity,
            command_origin="local.http",
            execution_profile=profile,
            web_presenter_session_id=fixtures.DatabaseMigrationTests._migration_fixture_id(
                identity + 50
            ),
        )
    add_attachment(connection)
    connection.execute(
        "UPDATE conversation_agent_turns SET state = 'outcome_unknown', revision = 3, "
        "claimed_generation_id = ?, started_at = created_at, terminal_at = created_at WHERE turn_id = ?",
        (
            fixtures.DatabaseMigrationTests._migration_fixture_id(1900),
            fixtures.DatabaseMigrationTests._migration_fixture_id(1002),
        ),
    )
    for identity, profile, request in (
        (2000, TEXT, "agent.run.request.sequential_conversation.v2"),
        (2100, OLD, REQUEST_OLD),
    ):
        fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
            connection, identity_base=identity, execution_profile=profile, request_schema_id=request
        )
    for identity, digit, profile in ((3000, "3", TEXT), (3100, "7", OLD)):
        fixtures.DatabaseMigrationTests._insert_sequential_delegation_fixture(
            connection,
            identity_base=identity,
            execution_profile=profile,
            physical_resource_digit=digit,
        )
    fixtures.DatabaseMigrationTests._insert_sequential_approval_fixture(
        connection, identity_base=3000
    )
    fixtures.DatabaseMigrationTests._insert_sequential_operation_fixture(
        connection, identity_base=3100, physical_resource_digit="7"
    )
    connection.execute(
        "INSERT INTO scoped_permission_grants "
        "(caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, "
        "authority_scope_json, authority_scope_digest, granted_by, granted_at, status) "
        "VALUES ('plugin.fixture', 'fixture.effect', 'critical', 'fixture.scope.v1', '{}', ?, "
        "'operator', '2026-09-06T12:00:00.000Z', 'active')",
        ("sha256:" + "f" * 64,),
    )


class OptionalContextualMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.template = Path(cls.temp.name) / "template.sqlite3"
        cls.base, cls.candidates = migrations()
        connection = connect_database(cls.template)
        try:
            run_migrations(connection, cls.base)
            populate(connection)
        finally:
            connection.close()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "upgrade.sqlite3"
        shutil.copyfile(self.template, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)

    def upgrade(self):
        return run_migrations(self.connection, (*self.base, *self.candidates))

    def test_populated_upgrade_preserves_all_rows_and_each_failed_migration_rolls_back(self):
        c = self.connection
        self.assertIn(
            "missing migration 0058",
            migration_compatibility_problem(
                applied=applied_migrations(c), expected=(*self.base, *self.candidates)
            ),
        )
        expected = snapshot(c)
        before_schema = schema(c)
        applied = self.base
        for candidate in self.candidates:
            with self.subTest(version=candidate.version):
                old_schema, ledger = schema(c), applied_migrations(c)
                broken = replace(
                    candidate, sql=candidate.sql + "\nSELECT * FROM missing_rollback_probe;\n"
                )
                with self.assertRaises(MigrationError):
                    run_migrations(c, (*applied, broken))
                self.assertEqual(snapshot(c), expected)
                self.assertEqual(schema(c), old_schema)
                self.assertEqual(applied_migrations(c), ledger)
                self.assertFalse(c.in_transaction)
                applied = (*applied, candidate)
                self.assertEqual(run_migrations(c, applied), 1)
                self.assertEqual(snapshot(c), expected)
                self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(c.execute("PRAGMA quick_check").fetchone()[0], "ok")
        changed = {row[1] for row in schema(c) if row not in before_schema}
        self.assertEqual(
            changed,
            {
                "agent_run_sequential_composition_presets",
                "agent_run_sequential_delegations",
                "conversation_agent_turns",
                "agent_run_sequential_supervised_challenges",
                "conversation_agent_turns_web_presenter_cross_product_insert",
            },
        )

        def unchanged(rows):
            return tuple(row for row in rows if row[1] not in changed)

        self.assertEqual(unchanged(schema(c)), unchanged(before_schema))
        self.assertEqual(self.upgrade(), 0)
        self.assertIsNone(
            migration_compatibility_problem(
                applied=applied_migrations(c), expected=(*self.base, *self.candidates)
            )
        )
        with sqlite3.connect(self.path) as reopened:
            self.assertEqual(snapshot(reopened), expected)

    def test_challenges_accept_only_exact_old_and_new_profile_request_pairs(self):
        self.upgrade()
        c = self.connection
        for index, (profile, request) in enumerate(((OLD, REQUEST_OLD), (NEW, REQUEST_NEW))):
            fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
                c,
                identity_base=6000 + index * 100,
                execution_profile=profile,
                request_schema_id=request,
            )
        for index, (profile, request) in enumerate(
            (
                (OLD, REQUEST_NEW),
                (NEW, REQUEST_OLD),
                (NEW, "agent.run.request.sequential_conversation.v2"),
            )
        ):
            with (
                self.subTest(profile=profile, request=request),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                fixtures.DatabaseMigrationTests._insert_sequential_challenge_fixture(
                    c,
                    identity_base=7000 + index * 100,
                    execution_profile=profile,
                    request_schema_id=request,
                )

    def test_optional_profile_is_admitted_without_weakening_presenter_or_immutable_identity(self):
        self.upgrade()
        c = self.connection
        fixtures.DatabaseMigrationTests._insert_conversation_turn_fixture(
            c,
            identity_base=5000,
            command_origin="local.http",
            execution_profile=NEW,
            web_presenter_session_id=fixtures.DatabaseMigrationTests._migration_fixture_id(5050),
        )
        self.assertEqual(
            c.execute(
                "SELECT COUNT(*) FROM conversation_agent_turn_attachments WHERE turn_id=?",
                (fixtures.DatabaseMigrationTests._migration_fixture_id(5002),),
            ).fetchone()[0],
            0,
        )
        for profile, origin, presenter in (
            (NEW, "local.http", None),
            (NEW, "local.cli", fixtures.DatabaseMigrationTests._migration_fixture_id(5150)),
            (NEW.replace(".v2", ".v3"), "local.cli", None),
        ):
            c.execute("SAVEPOINT invalid_turn")
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    fixtures.DatabaseMigrationTests._insert_conversation_turn_fixture(
                        c,
                        identity_base=5100,
                        command_origin=origin,
                        execution_profile=profile,
                        web_presenter_session_id=presenter,
                    )
            finally:
                c.execute("ROLLBACK TO invalid_turn")
                c.execute("RELEASE invalid_turn")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            c.execute(
                "UPDATE conversation_agent_turns SET execution_profile=? WHERE turn_id=?",
                (NEW, fixtures.DatabaseMigrationTests._migration_fixture_id(1102)),
            )

    def test_presets_and_delegations_admit_new_identity_and_keep_constraints(self):
        self.upgrade()
        c = self.connection
        row = dict(
            c.execute("SELECT * FROM agent_run_sequential_composition_presets LIMIT 1").fetchone()
        )
        row.update(
            preset_id="preset_" + "3" * 32,
            revision="rev_" + "3" * 32,
            function_tool_execution_profile=NEW,
        )

        def insert():
            c.execute(
                "INSERT INTO agent_run_sequential_composition_presets ("
                + ", ".join(row)
                + ") VALUES ("
                + ", ".join("?" for _ in row)
                + ")",
                tuple(row.values()),
            )

        insert()
        row.update(
            preset_id="preset_" + "4" * 32,
            revision="rev_" + "4" * 32,
            function_tool_execution_profile=NEW.replace(".v2", ".v3"),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            insert()
        fixtures.DatabaseMigrationTests._insert_sequential_delegation_fixture(
            c, identity_base=8000, execution_profile=NEW
        )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "durable"):
            c.execute("DELETE FROM agent_run_sequential_delegations")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            c.execute(
                "UPDATE agent_run_sequential_delegations SET delegation_scope_digest=?, revision=revision+1",
                ("sha256:" + "e" * 64,),
            )
        self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
