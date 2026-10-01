"""Additive instruction profile preserves saved authority and unfinished work."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.sqlite.agents.sequential_presets.function_tool_replay import (
    rebuild_function_tool_preset,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    MigrationError,
    applied_migrations,
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import document
from tests.system.substrate.migration_profiles import fixtures
from tests.system.substrate.persistence import test_optional_contextual_profile_migrations as legacy
from tests.system.substrate.persistence.test_function_tool_session_migration import schema

OLD = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2"
NEW = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3"
FUTURE = "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4"
REQUEST = "agent.run.request.sequential_conversation_contextual.v4"
HELPERS = fixtures._DatabaseMigrationFixtures


def challenge(connection, *, identity, profile, request):
    # The historical fixture predates this nullable remote-only column. Keep
    # its local payload exact and let SQLite apply the existing NULL default.
    columns = tuple(c for c in fixtures.CHALLENGE_COLUMNS if c != "remote_channel_json")
    with patch.object(fixtures, "CHALLENGE_COLUMNS", columns):
        return HELPERS._insert_sequential_challenge_fixture(
            connection,
            identity_base=identity,
            execution_profile=profile,
            request_schema_id=request,
        )


def insert_row(connection, table, row):
    connection.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
        tuple(row.values()),
    )


class InstructionFunctionToolMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.template = Path(cls.temp.name) / "template.sqlite3"
        migrations = load_migrations()
        cls.base = tuple(m for m in migrations if m.version <= "0079")
        cls.additions = tuple(m for m in migrations if "0080" <= m.version <= "0083")
        if len(cls.additions) != 4:
            raise AssertionError("four additive instruction-profile migrations are required")
        connection = connect_database(cls.template)
        try:
            run_migrations(connection, cls.base)
            columns = tuple(c for c in fixtures.CHALLENGE_COLUMNS if c != "remote_channel_json")
            with patch.object(fixtures, "CHALLENGE_COLUMNS", columns):
                legacy.populate(connection)
            SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
                preset_id="preset_" + "9" * 32,
                revision="rev_" + "9" * 32,
                document=document(execution_profile=OLD),
                timestamp="2026-09-06T12:00:00.000Z",
            )
            HELPERS._insert_conversation_turn_fixture(
                connection,
                identity_base=1200,
                command_origin="local.cli",
                execution_profile=OLD,
                web_presenter_session_id=None,
            )
            challenge(connection, identity=2200, profile=OLD, request=REQUEST)
            HELPERS._insert_sequential_delegation_fixture(
                connection, identity_base=3200, execution_profile=OLD, physical_resource_digit="8"
            )
        finally:
            connection.close()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "upgrade.sqlite3"
        shutil.copyfile(self.template, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)

    def upgrade(self):
        return run_migrations(self.connection, (*self.base, *self.additions))

    def test_upgrade_preserves_all_rows_and_each_failed_step_rolls_back(self):
        connection = self.connection
        before, before_schema = legacy.snapshot(connection), schema(connection)
        applied = self.base
        for migration in self.additions:
            with self.subTest(version=migration.version):
                old_schema, ledger = schema(connection), applied_migrations(connection)
                broken = replace(migration, sql=migration.sql + "\nSELECT * FROM missing_probe;\n")
                with self.assertRaises(MigrationError):
                    run_migrations(connection, (*applied, broken))
                self.assertEqual(legacy.snapshot(connection), before)
                self.assertEqual(schema(connection), old_schema)
                self.assertEqual(applied_migrations(connection), ledger)
                self.assertFalse(connection.in_transaction)
                applied = (*applied, migration)
                self.assertEqual(run_migrations(connection, applied), 1)
                self.assertEqual(legacy.snapshot(connection), before)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
        changed = {row[1] for row in schema(connection) if row not in before_schema}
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
        self.assertEqual(
            tuple(row for row in schema(connection) if row[1] not in changed),
            tuple(row for row in before_schema if row[1] not in changed),
        )
        self.assertEqual(self.upgrade(), 0)
        with sqlite3.connect(self.path) as reopened:
            self.assertEqual(legacy.snapshot(reopened), before)

    def test_new_profile_is_admitted_but_future_profiles_are_not(self):
        self.upgrade()
        connection = self.connection
        preset = dict(
            connection.execute(
                "SELECT * FROM agent_run_sequential_composition_presets LIMIT 1"
            ).fetchone()
        )
        preset.update(
            preset_id="preset_" + "a" * 32,
            revision="rev_" + "a" * 32,
            function_tool_execution_profile=NEW,
        )
        insert_row(connection, "agent_run_sequential_composition_presets", preset)
        HELPERS._insert_sequential_delegation_fixture(
            connection, identity_base=4000, execution_profile=NEW
        )
        HELPERS._insert_conversation_turn_fixture(
            connection,
            identity_base=5000,
            execution_profile=NEW,
            command_origin="local.http",
            web_presenter_session_id=HELPERS._migration_fixture_id(5050),
        )
        preset.update(
            preset_id="preset_" + "b" * 32,
            revision="rev_" + "b" * 32,
            function_tool_execution_profile=FUTURE,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            insert_row(connection, "agent_run_sequential_composition_presets", preset)
        with self.assertRaises(sqlite3.IntegrityError):
            HELPERS._insert_sequential_delegation_fixture(
                connection, identity_base=4100, execution_profile=FUTURE
            )
        for identity, profile, presenter in (
            (5100, NEW, None),
            (5200, FUTURE, HELPERS._migration_fixture_id(5250)),
        ):
            with self.subTest(profile=profile), self.assertRaises(sqlite3.IntegrityError):
                HELPERS._insert_conversation_turn_fixture(
                    connection,
                    identity_base=identity,
                    execution_profile=profile,
                    command_origin="local.http",
                    web_presenter_session_id=presenter,
                )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            connection.execute(
                "UPDATE conversation_agent_turns SET execution_profile=? WHERE turn_id=?",
                (NEW, HELPERS._migration_fixture_id(1202)),
            )

    def test_challenges_keep_exact_profile_request_pairing(self):
        self.upgrade()
        for ordinal, (profile, request) in enumerate(
            ((legacy.OLD, legacy.REQUEST_OLD), (OLD, REQUEST), (NEW, REQUEST))
        ):
            challenge(
                self.connection, identity=6000 + ordinal * 100, profile=profile, request=request
            )
        for ordinal, (profile, request) in enumerate(
            ((NEW, legacy.REQUEST_OLD), (NEW, "agent.run.request.v1"), (FUTURE, REQUEST))
        ):
            with (
                self.subTest(profile=profile, request=request),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                challenge(
                    self.connection, identity=7000 + ordinal * 100, profile=profile, request=request
                )

    def test_new_saved_profile_replays_exactly_without_copying_grants(self):
        self.upgrade()
        connection = self.connection
        before_grants = legacy.snapshot(connection)["scoped_permission_grants"]
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
        service = SequentialAgentRunCompositionPresetService(
            presets=store,
            events=SQLiteEventStore(connection),
            transactions=transactions,
            revision_use=SimpleNamespace(has_nonterminal_for_preset_revision=lambda **_: False),
        )
        created = service.create(
            preset_id="preset_" + "c" * 32,
            document=document(execution_profile=NEW),
            timestamp="2026-09-30T12:00:00.000Z",
            command_origin="local.http",
            actor_id="local.node.operator",
        ).record
        with transactions.transaction() as scope:
            rebuilt = rebuild_function_tool_preset(
                connection, transactions=transactions, scope=scope, preset_id=created.preset_id
            )
        self.assertEqual(rebuilt, created)
        self.assertEqual(legacy.snapshot(connection)["scoped_permission_grants"], before_grants)


if __name__ == "__main__":
    unittest.main()
