"""Explicit gateway choices survive restart as intent, never as runtime custody."""

from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
    RemoteToolClientSelectionOutcomeUnknown,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.remote.client_selections import (
    SavedRemoteClientSelection,
    remote_client_selection_event,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionPersistenceError,
)
from tests.integration.extensions.mcp_gateway.catalog import (
    test_catalog_discovery as catalog_fixture,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import fault_server, reply, save_client_selection, tool
from tests.support.substrate.home import sqlite_storage_provider

from . import test_client_options as fixture


class RemoteClientSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteClientOptionsTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.RemoteClientOptionsTests.tearDownClass()

    def setUp(self):
        self.f = fixture.RemoteClientOptionsTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.options = self.f.catalog.issue(**self.f.query)
        self.values = dict(
            **self.f.query,
            remote_client_options_snapshot_id=self.options.remote_client_options_snapshot_id,
            option_id=self.options.options[0].option_id,
            expected_revision=0,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def save(self, **changes):
        return self.f.catalog.save_selection(**(self.values | changes))

    def clear(self, *, revision=1, **changes):
        return self.f.catalog.clear_selection(
            **(
                dict(
                    **self.f.query,
                    expected_revision=revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.cli",
                )
                | changes
            )
        )

    def read(self):
        return self.f.catalog.read_selection(**self.f.query)

    def test_native_snapshot_joins_history_and_parents_without_per_event_reads(self):
        saved = self.save().selection
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            store = SQLiteRemoteClientSelectionStore(
                database, transactions=SQLiteUnitOfWork(database)
            )
            for expected in (saved, None):
                if expected is None:
                    self.clear()
                    expected = self.read()
                statements = []
                database.set_trace_callback(statements.append)
                try:
                    self.assertEqual(store.get(saved.payload["selection_id"]), expected)
                finally:
                    database.set_trace_callback(None)
                reads = [sql for sql in statements if sql.lstrip().startswith(("SELECT", "WITH"))]
                self.assertEqual(len(reads), 1)
            with patch.object(store._events, "get_event", return_value=None) as custom:
                with self.assertRaises(RemoteClientSelectionPersistenceError):
                    store.get(saved.payload["selection_id"])
                self.assertTrue(custom.called)

    def test_saved_choice_restarts_as_intent_and_duplicate_cannot_reverse_clear(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection performed DNS")):
            self.assertIsNone(self.read())
            saved = self.save()
            self.assertFalse(saved.duplicate)
            self.assertEqual(saved.selection.payload["state"], "selected")
            self.assertEqual(saved.selection.payload["revision"], 1)
            self.assertEqual(last_event_sequence(self.f.home), before + 1)
            selected = self.f.select(self.options)
            self.assertEqual(self.f.catalog._require_saved_selection(selected), saved.selection)
            reopened = self.f.new_catalog()
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.read_selection(**self.f.query), saved.selection)
            with self.assertRaises(RemoteToolClientOptionsConflict):
                reopened.resolve(
                    **{
                        k: self.values[k]
                        for k in (
                            "source_id",
                            "connection_id",
                            "remote_client_options_snapshot_id",
                            "option_id",
                        )
                    }
                )
            cleared = self.clear()
            self.assertEqual(cleared.selection.payload["state"], "cleared")
            with self.assertRaises(RemoteToolClientOptionsConflict):
                self.f.catalog._require_saved_selection(selected)
            self.f.now[0] += 100
            after_clear = last_event_sequence(self.f.home)
            duplicate = self.save()
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.selection, cleared.selection)
            self.assertEqual(last_event_sequence(self.f.home), after_clear)
            self.assertNotIn(fixture.ENDPOINT, repr(saved) + repr(duplicate))

    def test_replaced_connection_stales_save_and_revision_fences_prevent_lost_updates(self):
        self.save()
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.save(idempotency_key=str(uuid4()))
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.clear(revision=0)
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.clear(command_origin="plugin")
        update_connection(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            connection_id=self.f.connection.connection_id,
            display_name="changed",
            settings={"endpoint": "https://mcp.example/changed"},
            secret_refs={},
            command_origin="local.cli",
        )
        with self.assertRaises(RemoteToolClientOptionsConflict):
            self.save(expected_revision=1, idempotency_key=str(uuid4()))
        self.assertEqual(self.read().payload["revision"], 1)
        self.f.catalog.close()
        # Withdrawal needs neither a current source nor an active mounted provider.
        self.assertEqual(self.clear().selection.payload["state"], "cleared")

    def test_lost_commit_acknowledgement_preserves_choice_and_same_key_does_not_rewrite(self):
        original = SQLiteUnitOfWork.transaction

        @contextmanager
        def lost(owner):
            with original(owner) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("fixture_ack_lost")

        with (
            patch.object(SQLiteUnitOfWork, "transaction", lost),
            self.assertRaises(RemoteToolClientSelectionOutcomeUnknown),
        ):
            self.save()
        current = self.read()
        self.assertEqual(current.payload["revision"], 1)
        before = last_event_sequence(self.f.home)
        duplicate = self.save()
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.selection, current)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_event_lineage_rebuilds_missing_projections_but_rejects_forged_actor(self):
        current = self.save().selection
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteClientSelectionStore(database, transactions=transactions)
            before = SQLiteEventStore(database).list_events()
            database.execute("DELETE FROM relations WHERE id = ?", (current.relation_id,))
            database.execute("DELETE FROM branes WHERE id = ?", (current.payload["selection_id"],))
            database.commit()
            with self.assertRaises(RemoteToolClientOptionsUnavailable):
                self.read()

            with transactions.transaction() as scope:
                self.assertEqual(
                    store.rebuild(scope=scope, selection_id=current.payload["selection_id"]),
                    current,
                )
            self.assertEqual(SQLiteEventStore(database).list_events(), before)
            kind, payload = remote_client_selection_event(
                current,
                SavedRemoteClientSelection(dict(current.payload, state="cleared", revision=2)),
            )
            SQLiteEventStore(database).append(
                event_type=kind,
                source="kernel.agent_tools",
                actor_id="fixture.foreign",
                payload=payload,
            )
            database.commit()
            with self.assertRaises(RemoteToolClientOptionsUnavailable):
                self.read()

    def test_failed_relation_write_cannot_leave_a_partial_choice_in_the_callers_transaction(self):
        current = self.save().selection
        replacement = SavedRemoteClientSelection(dict(current.payload, revision=2))
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteClientSelectionStore(database, transactions=transactions)
            before = SQLiteEventStore(database).list_events()
            original = store._write_relation

            def fail_after_write(*values):
                original(*values)
                raise RuntimeError("fixture_relation_ack_lost")

            with transactions.transaction() as scope:
                with (
                    patch.object(store, "_write_relation", fail_after_write),
                    self.assertRaises(RuntimeError),
                ):
                    store.compare_and_set(scope=scope, expected=current, replacement=replacement)
                self.assertEqual(store.get(current.payload["selection_id"]), current)
                self.assertEqual(SQLiteEventStore(database).list_events(), before)
        self.assertEqual(self.read(), current)


class RemoteClientSelectionCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog_fixture.CatalogDiscoveryTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        catalog_fixture.CatalogDiscoveryTests.tearDownClass()

    def setUp(self):
        self.f = catalog_fixture.CatalogDiscoveryTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def clear(self):
        return self.f.authority.clear_client_selection(
            **self.f.query,
            expected_revision=1,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def test_cleared_choice_blocks_catalog_inspection_without_authorizing_or_discovering(self):
        self.clear()
        options = self.f.authority.client_options(**self.f.query)
        before = last_event_sequence(self.f.home)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("inspection did DNS")),
            self.assertRaises(RemoteCatalogAuthorityUnavailable),
        ):
            self.f.authority.inspect(
                **self.f.query,
                remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                option_id=options.options[0].option_id,
            )
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_clear_and_identical_reselection_cannot_revive_prior_catalog_custody(self):
        self.f.authorize()
        with fault_server(
            self.f.http, lambda body, _: reply(body, {"tools": [tool("read")]})
        ) as requests:
            observed = self.f.discover()
        self.assertEqual(observed.status, "observed")
        self.assertEqual(len(requests), 1)
        self.clear()
        save_client_selection(
            self.f.authority,
            query=self.f.query,
            options=self.f.authority.client_options(**self.f.query),
            expected_revision=2,
        )
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.f.authorize()
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.f.discovery.observation(operation_id=observed.operation_id)
        self.assertEqual(
            self.f.discovery.inspect_operation(operation_id=observed.operation_id).status,
            "observed",
        )
