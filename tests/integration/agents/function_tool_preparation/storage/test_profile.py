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
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.tools.preparation import model as model_preparation
from branespace.app.services.agents.tools.preparation.changes import ProfilePreparationChangeTracker
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
    warm_function_tool_profile_configuration,
)
from branespace.app.services.agents.tools.preparation.selection import saved_tool_connection_ids
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections.lifecycle import commands as connections
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from tests.integration.agents.function_tool_preparation.storage import fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.substrate.persistence import test_conversation_storage as native


class SelectedProfileContract(fixture.ProfileFixture):
    def test_real_profile_preparation_reuses_configuration_without_writing_or_dispatching(self):
        before = self.events()
        warm_function_tool_profile_configuration(**self.arguments())
        first, second = self.prepare(), self.prepare()
        self.assertEqual(first.record, self.preset)
        self.assertIsNot(first.record, second.record)
        self.assertIs(first.agent.model.handler, second.agent.model.handler)
        first.require_current()
        second.require_current()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_selected_settings_change_invalidates_retained_configuration(self):
        old = self.prepare()
        fixture.replace_settings(self, old.agent.caller_activation)
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        current = self.prepare()
        self.assertNotEqual(current.worker_settings, old.worker_settings)
        current.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()

    def test_replaced_profile_requires_new_explicit_revision(self):
        old = self.prepare()
        with self.reopen().session() as session:
            self.preset = (
                fixture.preset_service(session)
                .replace(
                    preset_id=self.preset.preset_id,
                    expected_revision=self.preset.revision,
                    document=replace(self.document, display_name="Explicitly revised"),
                    timestamp=TIME,
                    **ORIGIN,
                )
                .record
            )
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            prepare_function_tool_profile(
                **(self.arguments() | {"expected_revision": old.record.revision})
            )
        self.assertEqual(self.prepare().record, self.preset)

    def test_selected_disable_denies_retained_and_new_preparations(self):
        old = self.prepare()
        disable_plugin(
            home=self.home,
            plugin_id=self.document.agent_provider_plugin_id,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            self.prepare()

    def test_reopen_and_remount_reads_same_durable_profile(self):
        old = self.prepare()
        asyncio.run(self.mounted.stop())
        self.provider = self.reopen()
        self.mount()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        self.assertEqual(self.prepare().record, self.preset)

    def test_dependency_commit_inside_options_callback_prevents_configuration_publication(self):
        old = self.prepare()
        fixture.replace_settings(self, old.agent.caller_activation)
        resolve = model_preparation.resolve_model_provider_option

        def change_dependency(**kwargs):
            result = resolve(**kwargs)
            fixture.replace_settings(self, old.agent.caller_activation)
            return result

        with (
            patch.object(model_preparation, "resolve_model_provider_option", change_dependency),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            self.prepare()
        self.prepare().require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        self.assertEqual(self.source.requests(), [])

    def test_unrelated_profile_commit_preserves_exact_cached_configuration(self):
        old = self.prepare()
        with self.reopen().session() as session:
            fixture.preset_service(session).create(
                preset_id="preset_" + uuid4().hex,
                document=replace(self.document, display_name="Another Profile"),
                timestamp=TIME,
                **ORIGIN,
            )
        with patch.object(
            model_preparation,
            "resolve_model_provider_option",
            side_effect=AssertionError("unrelated change recompiled the model"),
        ):
            old.require_current()
            self.assertEqual(self.prepare().record, self.preset)

    def test_unavailable_frontier_invalidates_without_resurrecting_retained_configuration(self):
        old = self.prepare()
        with (
            patch.object(
                ProfilePreparationChangeTracker,
                "changes_since",
                side_effect=ProfilePreparationChangesUnavailable("injected"),
            ),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            old.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        self.prepare().require_current()


class SQLiteProfileTests(SelectedProfileContract, unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = ensure_home(Path(self.temp.name)).resolve()
        initialize_selected_core(self.home)
        self.provider = self.reopen()
        fixture.arrange(self)

    def reopen(self):
        return select_core_storage(self.home).conversation_storage()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLProfileTests(SelectedProfileContract, unittest.TestCase):
    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(fixture.drop_native_namespace, self.destination)
        fixture.arrange(self)

    reopen = native.PostgreSQLConversationStorageTests.reopen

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


class ConnectedProfileContract(fixture.ProfileFixture):
    connection_model = True

    def test_selected_connection_dependency_invalidates_profile_after_metadata_change(self):
        old = self.prepare()
        self.assertIn(
            ("connection", self.connection.connection_id), old._configuration.dependency_keys
        )
        self.assertIn(
            ("connection_type", fixture.CONNECTION_TYPE), old._configuration.dependency_keys
        )
        connections.update_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection.connection_id,
            display_name="Explicitly updated fixture",
            settings={},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        current = self.prepare()
        current.require_current()
        with self.assertRaises(FunctionToolProfileUnavailable):
            old.require_current()
        self.assertEqual(self.source.requests(), [])


class SQLiteConnectedProfileTests(ConnectedProfileContract, unittest.TestCase):
    setUp = SQLiteProfileTests.setUp
    reopen = SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConnectedProfileTests(ConnectedProfileContract, unittest.TestCase):
    setUp = PostgreSQLProfileTests.setUp
    reopen = PostgreSQLProfileTests.reopen
