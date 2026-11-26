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

    def test_catalog_source_and_unique_authorization_share_one_read(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        combined = SQLiteAuthorizationCeremonyStore.get_catalog_source_inputs
        read_counts = []

        def observe(store, **selectors):
            owner = store._projection
            with patch.object(owner, "_read", wraps=owner._read) as read:
                result = combined(store, **selectors)
                read_counts.append(read.call_count)
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    combined(store, **(selectors | {"expected_authorization_id": str(uuid4())}))
                return result

        with (
            patch.object(SQLiteAuthorizationCeremonyStore, "get_catalog_source_inputs", observe),
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "authorization_id_for_connection",
                side_effect=AssertionError("repeated connection authorization lookup"),
            ),
        ):
            observed = self.read(maintenance=True, readiness_revision=self.revision)
        self.assertEqual(observed.journal, self.journal)
        self.assertTrue(read_counts)
        self.assertEqual(set(read_counts), {1})

    def test_oauth_selected_equivalence_retains_lineage_and_rejects_change_back(self):
        selected = (("saved", self.journal.terminal_fact["tool_definition_digests"][0]),)
        with fault_server(
            self.f.http, lambda body, _: reply(body, {"tools": [tool("saved"), tool("extra")]})
        ):
            refreshed = self.f.discover()
        self.assertEqual(refreshed.status, "observed")
        with patch("socket.getaddrinfo", side_effect=AssertionError("Readiness rediscovered")):
            fresh = self.read(_selected_definitions=selected)
        self.assertEqual(fresh.journal, self.journal)
        self.assertGreater(fresh.readiness_revision, self.revision)
        # The unselected addition is harmless, but description remains part of
        # the exact reviewed definition and its change cannot be erased later.
        changed = tool("saved") | {"description": "A changed remote tool description"}
        with fault_server(
            self.f.http, lambda body, _: reply(body, {"tools": [changed, tool("extra")]})
        ):
            self.assertEqual(self.f.discover().status, "observed")
        with self.assertRaises(discovery.RemoteCatalogObservationChanged):
            self.read(_selected_definitions=selected)
        with fault_server(
            self.f.http, lambda body, _: reply(body, {"tools": [tool("saved"), tool("extra")]})
        ):
            self.assertEqual(self.f.discover().status, "observed")
        with self.assertRaises(discovery.RemoteCatalogObservationChanged):
            self.read(_selected_definitions=selected)

    def test_each_saved_read_joins_authorization_once_and_retains_exact_observation(self):
        original_read = SQLiteAuthorizationCeremonyStore.get_for_binding_digest
        provider = self.f.catalog._provider
        acquire = provider.phase_session
        joins, readers = [], []

        def read_authorization(store, *args, **kwargs):
            joins.append(store._db)
            return original_read(store, *args, **kwargs)

        @contextmanager
        def phase(owner, **kwargs):
            self.assertIs(owner, provider)
            with acquire(**kwargs) as opened:
                readers.append(opened._session)
                yield opened

        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore, "get_for_binding_digest", read_authorization
            ),
            patch.object(type(provider), "phase_session", phase),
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
        self.assertEqual(len(readers), 2)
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
        acquire = provider.phase_session

        @contextmanager
        def lost_read_reply(owner, **kwargs):
            self.assertIs(owner, provider)
            with acquire(**kwargs) as opened:
                original = opened.admitted_read

                @contextmanager
                def lose_reply(phase):
                    self.assertIs(phase, opened)
                    # Complete the native rollback, then lose its completion
                    # proof before the observation can be returned.
                    with original() as selected:
                        readers.append(selected[0])
                        yield selected
                    raise TransactionRollbackOutcomeUnknownError("fixture lost read reply")

                with patch.object(type(opened), "admitted_read", lose_reply):
                    yield opened

        with (
            patch.object(type(provider), "phase_session", lost_read_reply),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(readers), 1)
        for reader in readers:
            with self.assertRaises(TransactionScopeError):
                reader.require_coherent_read()

        # A pooled selected lease completes independently of physical close.
        # Delaying that completion must still expire the fixed witness.
        readers.clear()
        current_ms = [anchor]

        @contextmanager
        def late_release(owner, **kwargs):
            self.assertIs(owner, provider)
            with acquire(**kwargs) as selected:
                readers.append(selected._session)
                yield selected
            current_ms[0] = expiry

        clock = SimpleNamespace(
            time_ns=lambda: current_ms[0] * 1_000_000,
            monotonic_ns=lambda: monotonic,
        )
        with (
            patch.object(saved_observations, "time", clock),
            patch.object(type(provider), "phase_session", late_release),
            self.assertRaises(discovery.RemoteCatalogDiscoveryUnavailable),
        ):
            self.read(maintenance=True)
        self.assertEqual(len(readers), 1)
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
