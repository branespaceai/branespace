"""Public custom-source commands derive commitments and suppress repeat mutations."""

from __future__ import annotations

import unittest
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
    CustomRemoteSourceConflict,
    CustomRemoteSourceOutcomeUnknown,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_EVENTS
from tests.integration.extensions.mcp_gateway.clients import test_custom_sources as fixture
from tests.support.connections.fixtures import last_event_sequence
from tests.support.substrate.home import sqlite_storage_provider


class CustomSourceFixture:
    @classmethod
    def setUpClass(cls):
        fixture.CustomRemoteSourceTests.setUpClass()
        cls.addClassCleanup(fixture.CustomRemoteSourceTests.tearDownClass)

    def setUp(self):
        self.f = fixture.CustomRemoteSourceTests()
        self.f.addCleanup = self.enterContext(ExitStack()).callback
        self.f.setUp()


class RemoteSourceCommandTests(CustomSourceFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.commands = CustomRemoteSourceCommands(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
        )
        self.body = dict(
            connection_id=self.f.connection.connection_id,
            public_name=self.f.content["public_name"],
            endpoint_setting_field=self.f.content["endpoint_setting_field"],
            authentication_class="none",
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    @staticmethod
    def transition(source):
        return dict(
            source_brane_id=source.source_brane_id,
            expected_revision=source.revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def test_stale_revision_key_conflicts_and_disabled_or_deleted_updates_publish_nothing(self):
        first = self.commands.create(**self.body).source
        old = self.body | self.transition(first)
        current = self.commands.update(**old).source
        before = last_event_sequence(self.f.home)
        with self.assertRaises(CustomRemoteSourceConflict):
            self.commands.update(**(old | {"idempotency_key": str(uuid4())}))
        with self.assertRaises(CustomRemoteSourceConflict):
            self.commands.create(**(self.body | {"public_name": "Changed"}))
        self.assertEqual(last_event_sequence(self.f.home), before)
        disabled = self.commands.disable(**self.transition(current)).source
        with self.assertRaises(CustomRemoteSourceConflict):
            self.commands.update(**(self.body | self.transition(disabled)))
        deleted = self.commands.delete(**self.transition(disabled)).source
        with self.assertRaises(CustomRemoteSourceConflict):
            self.commands.update(**(self.body | self.transition(deleted)))
        self.assertEqual(self.f.read(first), deleted)

    def test_unconfirmed_transaction_boundary_keeps_the_key_unknown_without_recreating_source(self):
        create = SQLiteRemoteSourceStore.create

        def lose_after_append(store, **command):
            append = store._events.append

            def lost(**values):
                result = append(**values)
                if values["event_type"] == REMOTE_SOURCE_EVENTS[0]:
                    store._transactions._execute_owned_transaction("COMMIT")
                    raise RuntimeError("fixture_private_early_commit")
                return result

            with patch.object(store._events, "append", lost):
                return create(store, **command)

        before = last_event_sequence(self.f.home)
        with (
            patch.object(SQLiteRemoteSourceStore, "create", lose_after_append),
            self.assertRaises(CustomRemoteSourceOutcomeUnknown),
        ):
            self.commands.create(**self.body)
        self.assertEqual(last_event_sequence(self.f.home), before + 1)
        with self.assertRaises(CustomRemoteSourceOutcomeUnknown):
            self.commands.create(**self.body)
        self.assertEqual(last_event_sequence(self.f.home), before + 1)
