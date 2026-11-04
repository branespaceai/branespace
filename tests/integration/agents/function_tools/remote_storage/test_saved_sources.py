"""Saved MCP metadata owns one selected snapshot, including runtime currentness."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections import disable_connection
from branespace.app.services.governance.connections.catalog.authority import CATALOG_CALLER
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_currentness_facts as native_fixture
from tests.integration.agents.function_tools.storage import test_launch as launch_fixture

from .fixture import RemoteExecutionFixture


class SavedSourceContract(RemoteExecutionFixture):
    def saved_source(self):
        (tool,) = self.profile.remote_tools
        return tool._binding_observation(maintenance=True, admitted_run=True)

    def test_saved_source_owns_one_snapshot_without_independent_runtime_reads(self):
        self.arrange_profile()
        acquire = self.provider.phase_session
        reader = self.provider.preparation_reader()
        self.addCleanup(reader.close)
        acquisitions, sessions = [], []

        @contextmanager
        def phase(provider, **values):
            self.assertIs(provider, self.provider)
            acquisitions.append(values)
            with acquire(**values) as owner:
                sessions.append(owner._session)
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", phase),
            patch.object(type(self.provider), "session", side_effect=AssertionError("Unowned source read")),
            patch.object(type(reader), "read", side_effect=AssertionError("Independent runtime read")),
        ):
            observed = self.saved_source()
        self.assertEqual(observed.selection.connection_id, self.connection.connection_id)
        self.assertEqual(len(acquisitions), 1)
        self.assertTrue(acquisitions[0]["readonly"])
        with self.assertRaises(TransactionScopeError):
            sessions[0].require_coherent_read()

    def test_saved_source_reads_a_normal_disconnect_before_reuse(self):
        self.arrange_profile()
        self.saved_source()
        disable_connection(
            home=self.home, storage_provider=self.provider,
            connection_id=self.connection.connection_id, command_origin="local.cli",
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.saved_source()

    def test_saved_source_observes_runtime_revocation_in_its_snapshot(self):
        self.arrange_profile()
        self.saved_source()
        disable_plugin(
            home=self.home, storage_provider=self.provider, plugin_source_roots=(self.root,),
            plugin_id=CATALOG_CALLER, command_origin="local.cli",
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.saved_source()

    def test_saved_source_cannot_escape_failed_snapshot_cleanup(self):
        self.arrange_profile()
        acquire = self.provider.phase_session
        observed = []

        @contextmanager
        def phase(provider, **values):
            self.assertIs(provider, self.provider)
            with acquire(**values) as owner:
                read = owner.admitted_read

                @contextmanager
                def lost_cleanup(observation):
                    self.assertIs(observation, owner)
                    with read() as opened:
                        yield opened
                    observed.append(opened[0])
                    raise TransactionRollbackOutcomeUnknownError("Fixture lost read completion")

                with patch.object(type(owner), "admitted_read", lost_cleanup):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", phase),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.saved_source()
        self.assertEqual(len(observed), 1)
        with self.assertRaises(TransactionScopeError):
            observed[0].require_coherent_read()


class SQLiteSavedSourceTests(SavedSourceContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required")
class PostgreSQLSavedSourceTests(SavedSourceContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class _NativeSavedSourceFixture(native_fixture._NativeFactsFixture):
    setUp = native_fixture._NativeFactsFixture.setup_selected_fixture


class MySQLSavedSourceTests(_NativeSavedSourceFixture, SavedSourceContract, launch_fixture.MySQLRestoreFixture):
    fixture_type = launch_fixture.MySQLRestoreFixture
    reopen = launch_fixture.MySQLLaunchTests.reopen


class OracleSavedSourceTests(_NativeSavedSourceFixture, SavedSourceContract, launch_fixture.OracleRestoreFixture):
    fixture_type = launch_fixture.OracleRestoreFixture


class SQLServerSavedSourceTests(
    _NativeSavedSourceFixture, SavedSourceContract, launch_fixture.SQLServerRestoreFixture,
):
    fixture_type = launch_fixture.SQLServerRestoreFixture
