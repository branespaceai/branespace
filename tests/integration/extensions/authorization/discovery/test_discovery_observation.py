"""One fresh source observation per OAuth input join, without retaining authority."""

from __future__ import annotations

import sys
import unittest
from contextlib import closing, contextmanager, nullcontext

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
    _MountedRuntimeNamespaceChanged,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_PUBLISHED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_STEWARD_PLUGIN_ID,
)
from tests.integration.extensions.mcp_gateway.catalog.test_catalog_parent_reads import (
    allow_canonical_corruption,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.substrate.home import sqlite_session

from . import test_discovery_sources as custom_fixture


class _DiscoveryInspection:
    setUp = custom_fixture.OAuthDiscoverySourceTests.setUp
    commands_for = custom_fixture.OAuthDiscoverySourceTests.commands_for
    new_connection = custom_fixture.OAuthDiscoverySourceTests.new_connection
    registration_command = custom_fixture.OAuthDiscoverySourceTests.registration_command
    selection_setup = custom_fixture.OAuthDiscoverySourceTests.selection_setup
    review_patch = staticmethod(custom_fixture.OAuthDiscoverySourceTests.review_patch)
    selection_patch = staticmethod(custom_fixture.OAuthDiscoverySourceTests.selection_patch)

    @contextmanager
    def discoveries(self, *, materializers=False):
        # Imported aliases still execute this exact function body. Count that
        # body instead of coupling the test to the observation's private owner.
        targets = {discover_source_plugins.__code__}
        if materializers:
            targets.update(
                (
                    RuntimePublicationMetadata.source_discovery.__code__,
                    RuntimePublicationMetadata.materialize_activation_candidates.__code__,
                )
            )
        previous = sys.getprofile()
        calls = []

        def profile(frame, event, argument):
            if event == "call" and frame.f_code in targets:
                calls.append(frame.f_code.co_name)
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            yield calls
        finally:
            sys.setprofile(previous)

    def inspect_source(self, source, *, runtime=None, mounted=False):
        def inspect():
            generation = self.runtime if runtime is None else runtime
            source_fence = (
                _borrow_published_runtime_sources(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    runtime=generation,
                    mounted_runtime=self.commands._mounted,
                )
                if mounted
                else nullcontext(None)
            )
            with (
                source_fence as source_inputs,
                closing(connect_existing_database(database_path(self.home))) as database,
            ):
                transactions = SQLiteUnitOfWork(database)
                with transactions.transaction():
                    return inspect_oauth_discovery_source(
                        home=self.home,
                        plugin_source_roots=self.roots,
                        runtime=generation,
                        source_id=source if type(source) is str else source.source_brane_id,
                        revision=None if type(source) is str else source.revision,
                        connection_id=self.connection.connection_id,
                        consumer_class=getattr(self, "consumer_class", "remote_mcp"),
                        callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                        _source_inputs=source_inputs,
                        storage_session=sqlite_session(database, transactions),
                    )

        with self.commands._mounted.open_operation_scope() as scope:
            return scope._run_while_active(inspect)

    def assert_canonical_registration_required_after_join(self, source):
        original = self.inspect_source(source)
        before = last_event_sequence(self.home)
        with (
            closing(connect_existing_database(database_path(self.home))) as database,
            allow_canonical_corruption(database),
        ):
            row = database.execute(
                "SELECT sequence, actor_id FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.registration_id') = ?",
                (REGISTRATION_PUBLISHED_EVENT, original.registration.payload["registration_id"]),
            ).fetchone()
            self.assertIsNotNone(row)
            try:
                database.execute(
                    "UPDATE events SET actor_id = 'invalid.registration.actor' WHERE sequence = ?",
                    (row["sequence"],),
                )
                with self.assertRaises(OAuthDiscoverySourceUnavailable):
                    self.inspect_source(source)
                self.assertEqual(last_event_sequence(self.home), before)
            finally:
                database.execute(
                    "UPDATE events SET actor_id = ? WHERE sequence = ?",
                    (row["actor_id"], row["sequence"]),
                )
        self.assertEqual(self.inspect_source(source), original)
        self.assertEqual(last_event_sequence(self.home), before)


class CustomDiscoveryObservationTests(_DiscoveryInspection, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        custom_fixture.OAuthDiscoverySourceTests.setUpClass.__func__(cls)

    selected = custom_fixture.OAuthDiscoverySourceTests.selected

    def test_mounted_join_cannot_reuse_a_restored_activation_namespace(self):
        source, *_ = self.selected()
        expected = self.inspect_source(source, mounted=True)
        arguments = {
            "home": self.home,
            "plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "plugin_source_roots": self.roots,
            "command_origin": "local.cli",
        }
        disable_plugin(**arguments)
        enable_plugin(**arguments)
        self.assertTrue(activate_plugin(**arguments).activated)
        # The same release and current parents still join without a mounted
        # publication. Its committed disable/restore history forbids reuse.
        self.assertEqual(self.inspect_source(source), expected)
        before = last_event_sequence(self.home)
        with self.discoveries(materializers=True) as reads:
            for _ in range(2):
                with self.assertRaises(_MountedRuntimeNamespaceChanged):
                    self.inspect_source(source, mounted=True)
            self.assertEqual(reads, [])
        self.assertEqual(last_event_sequence(self.home), before)

    def test_custom_registration_still_requires_its_canonical_actor(self):
        source, *_ = self.selected()
        self.assert_canonical_registration_required_after_join(source)
