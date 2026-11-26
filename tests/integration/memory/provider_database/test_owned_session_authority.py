"""Closed Memory binding checks join their exact selected callback transaction."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from branespace.app.runtime.plugins import sources as source_queries
from branespace.app.services.extensions.management.lifecycle import queries as lifecycle_queries
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.permissions import storage as permission_storage
from branespace.app.services.memory.operation_databases.database_facets import (
    _prepare_memory_observe_database_facet,
)
from branespace.app.services.memory.provider_databases import commands, queries
from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.integration.memory.provider_database import test_selected_callbacks
from tests.integration.memory.provider_database.test_selected_actual_plugin import (
    InstalledMemoryContract,
)
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.memory.providers.installed import PLUGIN_ID
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class OwnedSessionAuthorityContract:
    initialize_plugin = InstalledMemoryContract.initialize_plugin
    materialize = InstalledMemoryContract.materialize
    grant = InstalledMemoryContract.grant

    def prepare(self):
        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        prepared = _prepare_memory_observe_database_facet(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=participant.participant,
        )._provider_database
        scope = self.enterContext(self.mounted.open_operation_scope())
        return prepared, commands._MemoryProviderSessionAuthority(prepared, scope)

    def controller(self, prepared, authority, *, provider=None):
        def current():
            commands._revalidate_prepared_memory_provider_database(prepared)

        return SelectedMemoryCorpusController(
            storage_provider=self.provider if provider is None else provider,
            owner=self.owner,
            purpose="pin",
            generation_pin=None,
            causal_exclusion_id="closed-authority-fixture",
            require_authority=current,
            require_session_authority=authority,
        )

    def revoke(self):
        disable_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def test_owned_read_joins_callback_and_checks_release_after_cleanup(self):
        prepared, authority = self.prepare()
        original = commands._revalidate_prepared_memory_provider_database
        phases = []

        def check(prepared, *, storage_session=None):
            phases.append("outside" if storage_session is None else "inside")
            if storage_session is not None:
                storage_session.require_coherent_read()
            return original(prepared, storage_session=storage_session)

        with (
            patch.object(commands, "_revalidate_prepared_memory_provider_database", check),
            self.controller(prepared, authority) as operation,
        ):
            operation.provider_context.with_transaction(lambda view: view.snapshot())
        self.assertEqual(phases, ["outside", "inside", "outside"])
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_READ)

    def test_revocation_before_admission_denies_before_provider_work(self):
        prepared, authority = self.prepare()
        original = commands._revalidate_prepared_memory_provider_database
        with self.controller(prepared, authority) as operation:
            self.revoke()
            with (
                patch.object(
                    commands, "_revalidate_prepared_memory_provider_database", wraps=original
                ) as checks,
                self.assertRaises(MemoryCorpusUnavailable),
            ):
                operation.provider_context.with_transaction(
                    lambda _view: self.fail("Provider work ran")
                )
            self.assertEqual(checks.call_count, 1)
            self.assertIsNotNone(checks.call_args.kwargs["storage_session"])
            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(
                    lambda _view: self.fail("Revoked context ran")
                )
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )

    def test_committed_revocation_after_read_cleanup_withholds_result(self):
        prepared, authority = self.prepare()
        called, revoked = [], []
        armed = False
        original = type(self.provider).phase_session

        @contextmanager
        def phase(receiver, *args, **kwargs):
            nonlocal armed
            with original(receiver, *args, **kwargs) as owner:
                yield owner
            if receiver is self.provider and armed:
                # Commit only after the original read releases its native lease.
                # This race is valid even for SQLite's default rollback journal.
                armed = False
                self.revoke()
                revoked.append(True)

        def work(view):
            nonlocal armed
            view.snapshot()
            called.append(True)
            armed = True
            return "must not escape"

        with (
            patch.object(type(self.provider), "phase_session", phase),
            self.controller(prepared, authority) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(work)
        self.assertEqual(called, [True])
        self.assertEqual(revoked, [True])
        self.assertFalse(armed)
        snapshot = operation.freeze_and_revoke()
        self.assertEqual(snapshot.sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK)
        self.assertTrue(snapshot.revoked)
        self.assertFalse(snapshot.outcome_unknown)
        with self.assertRaises(MemoryCorpusUnavailable):
            operation.provider_context.with_transaction(
                lambda _view: self.fail("Revoked context ran")
            )

    def test_admitted_read_reuses_raw_corpus_rows_only_inside_exact_callback(self):
        prepared, authority = self.prepare()
        seen = []
        with self.controller(prepared, authority) as operation:

            def work(view):
                store = operation._session.memory_corpus
                generation, high_water = store._active_generation, store._high_water
                with (
                    patch.object(store, "_active_generation", wraps=generation) as generations,
                    patch.object(store, "_high_water", wraps=high_water) as high_waters,
                ):
                    first = view.snapshot()
                    self.assertEqual(view.snapshot(), first)
                    self.assertEqual(view.snapshot(), first)
                    seen.append((generations.call_count, high_waters.call_count))
                return first

            self.assertEqual(
                operation.provider_context.with_transaction(work),
                operation.provider_context.with_transaction(work),
            )
        self.assertEqual(seen, [(1, 1), (1, 1)])

    def test_read_session_release_failure_withholds_callback_result(self):
        prepared, authority = self.prepare()
        original = type(self.provider).phase_session
        called = []

        @contextmanager
        def release(provider, **kwargs):
            with original(provider, **kwargs) as owner:
                yield owner
            if called:
                raise RuntimeError("fixture read transport release failure")

        def work(view):
            view.snapshot()
            called.append(True)
            return "must not escape"

        with (
            self.controller(prepared, authority) as operation,
            patch.object(type(self.provider), "phase_session", release),
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(work)
        self.assertEqual(called, [True])
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.OUTCOME_UNKNOWN)

    def test_false_read_cleanup_receipt_withholds_result_as_unknown(self):
        prepared, authority = self.prepare()
        original = type(self.provider).phase_session
        captured = []

        @contextmanager
        def release(provider, **kwargs):
            with original(provider, **kwargs) as owner:
                yield owner
            if captured:
                captured[-1]._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        def work(view):
            captured.append(operation._session)
            return view.snapshot()

        with (
            self.controller(prepared, authority) as operation,
            patch.object(type(self.provider), "phase_session", release),
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(work)
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.OUTCOME_UNKNOWN)

    def test_read_release_interrupt_is_preserved_and_outcome_stays_unknown(self):
        class ReleaseInterrupt(BaseException):
            pass

        failure = ReleaseInterrupt()
        prepared, authority = self.prepare()
        original = type(self.provider).phase_session
        called = []

        @contextmanager
        def release(provider, **kwargs):
            with original(provider, **kwargs) as owner:
                yield owner
            if called:
                raise failure

        def work(view):
            called.append(True)
            return view.snapshot()

        with (
            self.controller(prepared, authority) as operation,
            patch.object(type(self.provider), "phase_session", release),
            self.assertRaises(ReleaseInterrupt) as caught,
        ):
            operation.provider_context.with_transaction(work)
        self.assertIs(caught.exception, failure)
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.OUTCOME_UNKNOWN)

    def test_transaction_replacement_cannot_release_cached_read_result(self):
        prepared, authority = self.prepare()
        caught = []
        with self.controller(prepared, authority) as operation:

            def work(view):
                result = view.snapshot()
                try:
                    operation._session._connection.execute("ROLLBACK")
                except Exception:
                    caught.append(True)
                return result

            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(work)

    def test_runtime_withdrawal_after_confirmed_cleanup_is_a_known_read_denial(self):
        prepared, authority = self.prepare()
        runtime = self.mounted.loading_result
        replacement = replace(runtime)
        original = type(self.provider).phase_session
        closed = False

        @contextmanager
        def release(provider, **kwargs):
            nonlocal closed
            with original(provider, **kwargs) as owner:
                yield owner
            closed = True

        with (
            self.controller(prepared, authority) as operation,
            patch.object(
                type(self.mounted),
                "loading_result",
                new_callable=PropertyMock,
                side_effect=lambda: replacement if closed else runtime,
            ),
            patch.object(type(self.provider), "phase_session", release),
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(lambda view: view.snapshot())
        self.assertTrue(closed)
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )

    def test_original_runtime_replacement_is_rejected_before_read_acquisition(self):
        prepared, authority = self.prepare()
        runtime = self.mounted.loading_result
        with self.controller(prepared, authority) as operation:
            with (
                patch.object(
                    type(self.mounted),
                    "loading_result",
                    new_callable=PropertyMock,
                    return_value=replace(runtime),
                ),
                patch.object(
                    type(self.provider), "phase_session", side_effect=AssertionError
                ) as read,
                self.assertRaises(MemoryCorpusUnavailable),
            ):
                operation.provider_context.with_transaction(lambda view: view.snapshot())
            read.assert_not_called()


class SQLiteOwnedSessionAuthorityTests(
    OwnedSessionAuthorityContract, SQLiteVectorFixture, unittest.TestCase
):
    def test_standalone_read_keeps_exact_owner_and_releases_before_discovery(self):
        prepared, _ = self.prepare()
        publication = self.mounted.loading_result._publication_metadata
        original_read = permission_storage.permission_read_session
        original_discovery = source_queries.discover_source_plugins
        original_facts = lifecycle_queries.configuration_facts_for_session
        active = []
        calls = []

        @contextmanager
        def read(home, provider, **kwargs):
            self.assertEqual(home, self.home)
            self.assertIs(provider, publication.storage_provider)
            self.assertIs(kwargs["expected_history"], publication.history)
            with original_read(home, provider, **kwargs) as session:
                active.append(session)
                try:
                    yield session
                finally:
                    active.remove(session)

        def facts(session, *, plugin_ids):
            self.assertEqual(active, [session])
            self.assertEqual(plugin_ids, (PLUGIN_ID,))
            calls.append("facts")
            return original_facts(session, plugin_ids=plugin_ids)

        def discover(roots):
            self.assertEqual(active, [])
            calls.append("discovery")
            return original_discovery(roots)

        with (
            patch.object(permission_storage, "permission_read_session", read),
            patch.object(lifecycle_queries, "configuration_facts_for_session", facts),
            patch.object(source_queries, "discover_source_plugins", discover),
            patch.object(
                type(publication.storage_provider),
                "session",
                side_effect=AssertionError("Legacy session reopened"),
            ),
        ):
            queries._revalidate_prepared_memory_provider_database(prepared)
        self.assertEqual(calls, ["facts", "discovery"])

    def test_runtime_replacement_during_read_cleanup_withholds_configuration(self):
        prepared, _ = self.prepare()
        runtime = self.mounted.loading_result
        replacement = replace(runtime)
        closed = False
        original_read = permission_storage.permission_read_session

        @contextmanager
        def read(*args, **kwargs):
            nonlocal closed
            with original_read(*args, **kwargs) as session:
                yield session
            closed = True

        with (
            patch.object(
                type(self.mounted),
                "loading_result",
                new_callable=PropertyMock,
                side_effect=lambda: replacement if closed else runtime,
            ),
            patch.object(permission_storage, "permission_read_session", read),
            patch.object(
                source_queries,
                "discover_source_plugins",
                side_effect=AssertionError("Stale facts reached discovery"),
            ) as discovery,
            self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable),
        ):
            queries._revalidate_prepared_memory_provider_database(prepared)
        self.assertTrue(closed)
        discovery.assert_not_called()

    def test_read_cleanup_failure_withholds_configuration(self):
        prepared, _ = self.prepare()
        original_read = permission_storage.permission_read_session

        @contextmanager
        def read(*args, **kwargs):
            with original_read(*args, **kwargs) as session:
                yield session
            raise RuntimeError("fixture read release failed")

        with (
            patch.object(permission_storage, "permission_read_session", read),
            patch.object(
                source_queries,
                "discover_source_plugins",
                side_effect=AssertionError("Unconfirmed facts reached discovery"),
            ) as discovery,
            self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable),
        ):
            queries._revalidate_prepared_memory_provider_database(prepared)
        discovery.assert_not_called()

    def test_foreign_provider_and_session_are_rejected(self):
        prepared, authority = self.prepare()
        foreign = test_selected_callbacks.SQLiteSelectedCallbackTests("runTest")
        self.addCleanup(foreign.doCleanups)
        foreign.setUp()
        with self.controller(prepared, authority, provider=foreign.provider) as operation:
            with patch.object(
                type(foreign.provider), "session", side_effect=AssertionError
            ) as acquire:
                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.provider_context.with_transaction(
                        lambda _view: self.fail("Foreign provider used")
                    )
                acquire.assert_not_called()
            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(lambda _view: None)
        with (
            foreign.provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                lifecycle_queries,
                "configuration_facts_for_session",
                side_effect=AssertionError("Foreign session reached configuration read"),
            ) as read,
        ):
            with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
                authority(session)
            read.assert_not_called()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "PostgreSQL fixture not configured"
)
class PostgreSQLOwnedSessionAuthorityTests(
    OwnedSessionAuthorityContract, PostgreSQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLOwnedSessionAuthorityTests(
    OwnedSessionAuthorityContract, MySQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleOwnedSessionAuthorityTests(
    OwnedSessionAuthorityContract, OracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerOwnedSessionAuthorityTests(
    OwnedSessionAuthorityContract, SQLServerVectorFixture, unittest.TestCase
):
    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        super().setUp()
        self.home = self.home / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
