"""Saved catalog currentness joins complete fresh OAuth facts exactly once."""

from __future__ import annotations

import time
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.authorizations.lifecycle import (
    readiness as resource_authorization,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog import discovery, saved_observations
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider

from . import test_oauth_mcp as fixture


class SavedCatalogConjunctiveReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(fixture.OAuthMcpCatalogTests.doClassCleanups)
        fixture.OAuthMcpCatalogTests.setUpClass()

    def setUp(self):
        self.f = fixture.OAuthMcpCatalogTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.authority = self.f.setup_catalog()
        with fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool("saved")]})):
            result = self.f.discover()
        self.assertEqual(result.status, "observed")
        self.journal = self.f.catalog._read(result.operation_id)
        with closing(connect_readonly_database(database_path(self.f.home))) as database:
            self.revision = SQLiteCatalogOperationStore(
                database, transactions=SQLiteUnitOfWork(database)
            ).require_observation_current(self.journal)
        self.selection = self.f.catalog._observations[result.operation_id].requirement.selection
        self.snapshot_id = self.selection.remote_client_options_snapshot_id

    def read(self, **kwargs):
        return self.f.catalog._saved_binding_observation_at(
            self.revision, self.snapshot_id, **kwargs
        )

    def test_each_saved_read_joins_authorization_once_and_retains_exact_observation(self):
        original_read = SQLiteAuthorizationCeremonyStore.get_for_binding_digest
        provider = self.f.catalog._provider
        joins, readers = [], []

        def read_authorization(store, *args, **kwargs):
            joins.append(store._db)
            return original_read(store, *args, **kwargs)

        class Readers:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as storage:
                    readers.append(storage)
                    yield storage

        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore, "get_for_binding_digest", read_authorization
            ),
            patch.object(self.f.catalog, "_provider", Readers()),
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            patch("socket.getaddrinfo", side_effect=AssertionError("DNS used")),
        ):
            observations = [
                self.read(maintenance=maintenance, readiness_revision=pinned)
                for maintenance, pinned in ((False, None), (True, self.revision))
            ]
        self.assertEqual(len(joins), 2)
        self.assertIsNot(joins[0], joins[1])
        for observation in observations:
            self.assertEqual(observation.journal, self.journal)
            self.assertEqual(observation.readiness_revision, self.revision)
            self.assertEqual(
                observation.authority.payload, self.journal.record.payload["authority_scope"]
            )
            self.assertEqual(
                observation.expires_at_epoch_ms, self.journal.terminal_fact["expires_at_epoch_ms"]
            )
        self.assertEqual(observations[0].selection, observations[1].selection)
        self.assertEqual(len(readers), 4)
        for reader in readers:
            with self.assertRaises(TransactionScopeError):
                reader.require_coherent_read()
        self.assertEqual(provider.connection_owner.state().active, 0)

        # Previously admitted metadata does not borrow the catalog-read grant
        # needed by NEW discovery. Invocation permission is checked elsewhere.
        revoked = catalog_grant_command(
            self.authority,
            action="revoke",
            authority_requirement_id=self.f.review.authority_requirement_id,
        )
        self.assertEqual(revoked.grant_status, "revoked")
        self.assertEqual(self.read(maintenance=True).journal, self.journal)

    def test_final_read_rejects_saved_selection_cleared_during_last_materialization(self):
        prepare = self.authority._prepare_catalog_participants
        changed = []

        def materialize(*args, **kwargs):
            result = prepare(*args, **kwargs)
            saved = self.authority._options.read_selection(
                source_id=self.selection.source_binding.payload["source_id"],
                connection_id=self.selection.connection_id,
            )
            changed.append(
                self.authority._options.clear_selection(
                    source_id=self.selection.source_binding.payload["source_id"],
                    connection_id=self.selection.connection_id,
                    expected_revision=saved.payload["revision"],
                    idempotency_key=str(uuid4()),
                    command_origin="local.cli",
                )
            )
            return result

        with (
            patch.object(self.authority, "_prepare_catalog_participants", materialize),
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            patch("socket.getaddrinfo", side_effect=AssertionError("DNS used")),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].selection.payload["state"], "cleared")
        with self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable):
            self.read(maintenance=True)

    def test_final_read_rejects_connection_changed_during_last_materialization(self):
        with closing(connect_readonly_database(database_path(self.f.home))) as database:
            connection = SQLiteConnectionStore(database).get(self.selection.connection_id)
        prepare = self.authority._prepare_catalog_participants
        changed = []

        def materialize(*args, **kwargs):
            result = prepare(*args, **kwargs)
            changed.append(
                update_connection(
                    storage_provider=sqlite_storage_provider(self.f.home),
                    home=self.f.home,
                    plugin_source_roots=self.f.roots,
                    connection_id=self.selection.connection_id,
                    display_name="Changed after materialization",
                    settings=dict(connection.settings),
                    secret_refs=dict(connection.secret_refs),
                    command_origin="local.cli",
                )
            )
            return result

        with (
            patch.object(self.authority, "_prepare_catalog_participants", materialize),
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            patch("socket.getaddrinfo", side_effect=AssertionError("DNS used")),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(changed), 1)
        with self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable):
            self.read(maintenance=True)

    def test_clock_fences_and_failed_final_read_closure_never_publish_currentness(self):
        observed = self.journal.terminal_fact["observed_at_epoch_ms"]
        expiry = self.journal.terminal_fact["expires_at_epoch_ms"]
        anchor, monotonic = observed + 30_000, time.monotonic_ns()
        for wall_end, mono_end, accepted in (
            (anchor - 1000, monotonic + 1_000_000, True),
            (expiry, monotonic + 1_000_000, False),
            (anchor, monotonic + (expiry - anchor) * 1_000_000, False),
        ):
            clock = SimpleNamespace(
                time_ns=unittest.mock.Mock(side_effect=[anchor * 1_000_000, wall_end * 1_000_000]),
                monotonic_ns=unittest.mock.Mock(side_effect=[monotonic, mono_end]),
            )
            with (
                self.subTest(wall_end=wall_end, accepted=accepted),
                patch.object(saved_observations, "time", clock),
            ):
                if accepted:
                    result = self.read(maintenance=True, readiness_revision=self.revision)
                    self.assertEqual(result.cutoff_ns, monotonic + (expiry - anchor) * 1_000_000)
                else:
                    with self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable):
                        self.read(maintenance=True, readiness_revision=self.revision)

        readers = []
        provider = self.f.catalog._provider

        class LostReadReply:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as selected:
                    readers.append(selected)
                    if len(readers) != 2:
                        yield selected
                        return
                    original = selected.read_snapshot

                    @contextmanager
                    def lose_reply():
                        # Complete the real selected snapshot's native rollback,
                        # then lose its completion proof before publication.
                        with original():
                            yield
                        raise TransactionRollbackOutcomeUnknownError("fixture lost read reply")

                    with patch.object(selected, "read_snapshot", lose_reply):
                        yield selected

        with (
            patch.object(self.f.catalog, "_provider", LostReadReply()),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(readers), 2)
        for reader in readers:
            with self.assertRaises(TransactionScopeError):
                reader.require_coherent_read()

        # A pooled selected lease completes independently of physical close.
        # Delaying that completion must still expire the fixed witness.
        readers.clear()
        current_ms = [anchor]

        class LateRelease:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as selected:
                    readers.append(selected)
                    yield selected
                if len(readers) == 2:
                    current_ms[0] = expiry

        clock = SimpleNamespace(
            time_ns=lambda: current_ms[0] * 1_000_000,
            monotonic_ns=lambda: monotonic,
        )
        with (
            patch.object(saved_observations, "time", clock),
            patch.object(self.f.catalog, "_provider", LateRelease()),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(readers), 2)
        self.assertEqual(current_ms[0], expiry)
        self.assertEqual(provider.connection_owner.state().active, 0)

    def test_application_maintenance_does_not_turn_metadata_into_token_readiness(self):
        metadata = next(
            fact.payload["candidate_metadata"]
            for fact in self.f.authorization.validations
            if fact.digest == self.f.authorization.pointer["validation_fact_digest"]
        )
        expired_clock = SimpleNamespace(time_ns=lambda: metadata["expires_at_epoch_ms"] * 1_000_000)
        with (
            patch.object(resource_authorization, "time", expired_clock),
            patch.object(self.f.vault, "read_secret", side_effect=AssertionError("Vault used")),
            patch("socket.getaddrinfo", side_effect=AssertionError("DNS used")),
        ):
            self.assertEqual(self.read(maintenance=True).journal, self.journal)
            with self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable):
                self.read(maintenance=False)
