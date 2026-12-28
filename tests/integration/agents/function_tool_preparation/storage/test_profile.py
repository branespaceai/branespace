"""Selected Profile preparation/currentness on actual SQLite and PostgreSQL.

This read-only slice does not run a model, tool, computer or sequential worker.
"""

import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile as prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.selection import saved_tool_connection_ids
from branespace.app.services.governance.connections.lifecycle import (
    commands as connections,  # noqa: F401
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.agents.function_tool_preparation.storage import fixture
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY


class SelectedProfileContract(fixture.ProfileFixture):
    def test_reopen_and_remount_reads_same_durable_profile(self):
        old = self.prepare()
        asyncio.run(self.mounted.stop())
        self.provider = self.reopen()
        self.mount()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        self.assertEqual(self.prepare().record, self.preset)


class SQLiteProfileTests(SelectedProfileContract, unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Bootstrap owns a newly created home and establishes its private ACL;
        # an inherited TemporaryDirectory ACL is not an admitted Windows home.
        self.home = ensure_home(Path(self.temp.name) / "home").resolve()
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        initialize_selected_core(self.home)
        self.provider = self.reopen()
        fixture.arrange(self)

    def reopen(self):
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        return selected.conversation_storage()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLProfileTests(SelectedProfileContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        # Selected runtime readers must never borrow the fixture administrator.
        # This existing owner provisions a separate LOGIN role and its exact
        # managed grants, then closes connections before dropping schema/role.
        self.profile_native = PostgreSQLRestoreFixture()
        self.addCleanup(self.profile_native.doCleanups)
        self.profile_native.setUp()
        self.destination = self.profile_native.runtime
        self.store_id = self.profile_native.identity.store_id
        self.provider = select_initialized_native_provider(
            self,
            self.profile_native.provider(),
            engine="postgresql",
            identity=self.profile_native.identity,
        )
        fixture.arrange(self)

    def reopen(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner

        owner = PostgreSQLConnectionOwner(
            self.destination,
            expected_revision=self.provider.expected_revision,
            expected_history=self.provider.expected_history,
        )
        self.addCleanup(owner.close)
        return replace(self.provider, connection_owner=owner)

    def test_native_choices_and_preparation_never_open_sqlite(self):
        with patch(
            "sqlite3.connect", side_effect=AssertionError("unselected SQLite")
        ) as sqlite_open:
            catalog = self.catalog()
            snapshot = catalog.issue(**QUERY)
            self.assertTrue(snapshot.options)
            catalog.resolve(
                tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                binding_ids=[snapshot.options[0].binding_id],
                **QUERY,
            )
            self.prepare().require_current()
            sqlite_open.assert_not_called()
        self.assertFalse(database_path(self.home).exists())

    def test_unavailable_catalog_history_has_no_saved_coordinate_or_sqlite_fallback(self):
        with (
            patch(
                "sqlite3.connect", side_effect=AssertionError("unselected SQLite")
            ) as sqlite_open,
        ):
            self.assertEqual(
                saved_tool_connection_ids(
                    home=self.home,
                    bindings=({"source_class": "remote_mcp"},),
                    storage_provider=self.provider,
                ),
                {},
            )
        sqlite_open.assert_not_called()
