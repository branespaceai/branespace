"""Real query admission and canonical authority changes through selected adapters."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.relevance.persistence.query_reads import (
    RelevanceQueryGrantReads,
    RelevanceQueryStorageReads,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryAuthorityRequest
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.runtime import test_selected_retrieval as fixture


class QueryAuthorityContract:
    def _cleanup_case(self):
        if self.case.doCleanups() is not True:
            self.fail("Nested selected fixture cleanup failed.")

    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self._cleanup_case)
        self.case.setUp()
        self.case.prepare_index()
        self.case.authorize_query()
        self.owner = self.case.composition.query_service
        self.grant = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID).active_grant
        self.reads = RelevanceQueryGrantReads(self.owner)

    def revoke(self):
        with self.case.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**asdict(self.grant), actor_id="synthetic.operator")

    def test_actual_query_uses_closed_facts_and_preserves_four_audit_boundaries(self):
        from branespace.app.services.relevance.runtime.context import (
            RelevanceQueryLocalExecutionBinding,
        )

        expected = self.reads.revision(self.grant)
        self.assertIs(type(expected), int)
        self.assertEqual(self.reads.closed_revision(self.grant), expected)
        with (
            patch.object(
                RelevanceQueryGrantReads, "revision", RelevanceQueryGrantReads.closed_revision
            ),
            patch.object(
                RelevanceQueryGrantReads,
                "snapshot",
                side_effect=AssertionError("Generic grant snapshot"),
            ),
            patch.object(
                RelevanceQueryLocalExecutionBinding,
                "_require_recovery_current",
                side_effect=AssertionError("Healthy query has no captured failure to recover"),
            ) as recovery,
        ):
            response = self.case.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.case.target, response.text)
        self.assertEqual(
            [event.payload["record"]["state"] for event in self.case.query_facts()],
            ["prepared", "prepared", "in_flight", "succeeded"],
        )
        self.assertEqual(self.case.call_log.read_text().splitlines(), ["called"])
        recovery.assert_not_called()
        self.assertFalse(self.case.query_facts()[-1].payload["record"]["availability_proven"])

    def test_revoke_and_same_value_regrant_preserve_canonical_occurrence(self):
        before = self.reads.closed_revision(self.grant)
        with self.case.storage.session(readonly=True) as session, session.read_snapshot():
            record, revision = session.scoped_permissions.get_current_with_event_revision(
                **asdict(self.grant)
            )
        self.assertEqual(before, revision)
        self.revoke()
        self.assertIsNone(self.reads.closed_revision(self.grant))
        with self.case.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                **asdict(self.grant),
                authority_scope=record.authority_scope,
                actor_id="synthetic.operator",
            )
        after = self.reads.closed_revision(self.grant)
        self.assertGreater(after, before)
        self.assertEqual(after, self.reads.revision(self.grant))
        self.assertFalse(
            self.owner._grant_is_current(
                self.grant, expected=self.grant, expected_revision=before, reads=self.reads
            )
        )

    def test_warm_reads_check_fresh_heads_without_rebuilding_unchanged_payloads(self):
        from branespace.data_layer.common.relevance.query import authority

        expected = self.reads.closed_revision(self.grant)
        original = authority._read_admitted_parts
        observations = []

        def observe(*args, **kwargs):
            result = original(*args, **kwargs)
            observations.append(tuple(row["record_role"] for row in result[1]))
            return result

        with patch.object(authority, "_read_admitted_parts", observe):
            self.assertEqual(self.reads.closed_revision(self.grant), expected)
            self.revoke()
            self.assertIsNone(self.reads.closed_revision(self.grant))
        self.assertEqual(len(observations), 2)
        self.assertEqual(set(observations[0]), {"retention_identity", "retention_grant"})
        self.assertIn("operation_grant", observations[1])
        self.assertNotIn("identity_binding", observations[1])

    def test_callback_committed_revocation_withholds_further_query_work(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        original = SelectedProjectionQueryController.with_snapshot
        completed = []

        def callback(controller, work):
            result = original(controller, work)
            completed.append(controller)
            if len(completed) == 1:
                self.revoke()
            return result

        with (
            patch.object(
                RelevanceQueryGrantReads, "revision", RelevanceQueryGrantReads.closed_revision
            ),
            patch.object(SelectedProjectionQueryController, "with_snapshot", callback),
        ):
            response = self.case.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())
        self.assertEqual(len(completed), 1)
        self.assertEqual(self.case.call_log.read_text().splitlines(), ["called"])

    def test_maintenance_revocation_after_snapshot_cleanup_withholds_callback_result(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        original = SelectedProjectionQueryController.with_snapshot
        completed = []

        def callback(controller, work):
            opened = controller._open_snapshot

            @contextmanager
            def release_then_revoke():
                with opened() as storage:
                    yield storage
                self.case.revoke(self.case.maintenance_authorization)

            def observe(view):
                result = work(view)
                completed.append(True)
                return result

            controller._open_snapshot = release_then_revoke
            return original(controller, observe)

        with patch.object(SelectedProjectionQueryController, "with_snapshot", callback):
            response = self.case.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())
        self.assertEqual(completed, [True])

    def test_closed_maintenance_facts_observe_revocation_and_poison_failed_worker(self):
        from branespace.app.services.relevance.maintenance.authorization import (
            RelevanceHostProjectionPermissionUnavailable,
            require_relevance_host_projection_maintenance_grant_record,
        )

        storage = self.owner._projection_storage
        scope = self.case.maintenance_authorization.maintenance_authority_scope
        reads = RelevanceQueryStorageReads(lambda: None)
        with reads.scope():
            before = reads.grant_record(storage, scope.grant)
            self.assertEqual(
                require_relevance_host_projection_maintenance_grant_record(
                    record=before, authority_scope=scope
                ),
                scope.grant,
            )
            self.case.revoke(self.case.maintenance_authorization)
            after = reads.grant_record(storage, scope.grant)
            self.assertNotEqual(before, after)
            with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
                require_relevance_host_projection_maintenance_grant_record(
                    record=after, authority_scope=scope
                )
            with (
                patch.object(
                    type(storage.provider),
                    "relevance_query_authority_facts",
                    side_effect=CoreStorageUnavailable,
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                reads.grant_record(storage, scope.grant)
            with self.assertRaises(CoreStorageUnavailable):
                reads.grant_record(storage, scope.grant)

    def test_closed_scope_rejects_foreign_thread_reentry_and_private_owner(self):
        with self.reads.scope(), ThreadPoolExecutor(max_workers=1) as executor:
            with self.assertRaises(CoreStorageUnavailable):
                executor.submit(self.reads.closed_revision, self.grant).result(timeout=30)
            provider_type = type(self.owner._storage_provider)
            original = provider_type.relevance_query_authority_facts

            def reenter(provider, request):
                self.reads.closed_revision(self.grant)
                return original(provider, request)

            with (
                patch.object(provider_type, "relevance_query_authority_facts", reenter),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.reads.closed_revision(self.grant)
            # A caught acquisition failure poisons this exact worker scope.
            with self.assertRaises(CoreStorageUnavailable):
                self.reads.closed_revision(self.grant)
        request = RelevanceQueryAuthorityRequest(
            self.owner._storage_history, PrincipalScope(str(uuid4()), str(uuid4())), self.grant
        )
        with self.assertRaises(
            (TransactionScopeError, ConversationStorageError, CoreStorageUnavailable)
        ):
            self.owner._storage_provider.relevance_query_authority_facts(request)
        with (
            patch.object(
                self.owner,
                "_storage_principal",
                replace(self.owner._storage_principal, private_space_id=str(uuid4())),
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.reads.closed_revision(self.grant)


class SQLiteQueryAuthorityTests(QueryAuthorityContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedRetrievalTests

    def test_standalone_query_grant_uses_fresh_closed_owner(self):
        from branespace.app.services.relevance.persistence import operations

        expected = self.reads.closed_revision(self.grant)
        with patch.object(operations, "query_storage", side_effect=AssertionError("Generic owner")):
            self.assertEqual(operations.query_grant_revision(self.owner, self.grant), expected)
            self.revoke()
            self.assertIsNone(operations.query_grant_revision(self.owner, self.grant))

    def test_closed_read_withholds_facts_after_selected_owner_substitution(self):
        provider_type = type(self.owner._storage_provider)
        original = provider_type.relevance_query_authority_facts
        for name in ("_storage_provider", "_storage_history", "_storage_principal"):
            before = getattr(self.owner, name)
            reads = RelevanceQueryGrantReads(self.owner)

            def substitute(provider, request, *, name=name):
                facts = original(provider, request)
                setattr(self.owner, name, object())
                return facts

            try:
                with self.subTest(name=name), reads.scope():
                    with (
                        patch.object(provider_type, "relevance_query_authority_facts", substitute),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        reads.closed_revision(self.grant)
                    setattr(self.owner, name, before)
                    # A caught failure cannot reopen this worker's scope.
                    with self.assertRaises(CoreStorageUnavailable):
                        reads.closed_revision(self.grant)
            finally:
                setattr(self.owner, name, before)

    def test_unconfirmed_native_cleanup_withholds_facts_and_poisoned_scope(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        from branespace.data_layer.common.relevance.query import authority

        original = authority.closed_read_phase

        @contextmanager
        def unconfirmed(*args, **values):
            with original(*args, **values) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with self.reads.scope():
            with (
                patch.object(authority, "closed_read_phase", unconfirmed),
                self.assertRaises(TransactionScopeError),
            ):
                self.reads.closed_revision(self.grant)
            with self.assertRaises(CoreStorageUnavailable):
                self.reads.closed_revision(self.grant)


class PostgreSQLQueryAuthorityTests(QueryAuthorityContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedRetrievalTests


@unittest.skipUnless(fixture.MYSQL_AVAILABLE, fixture.MYSQL_REQUIRED)
class MySQLQueryAuthorityTests(QueryAuthorityContract, unittest.TestCase):
    fixture_type = fixture.MySQLSelectedRetrievalTests


@unittest.skipUnless(fixture.ORACLE_AVAILABLE, fixture.ORACLE_REQUIRED)
class OracleQueryAuthorityTests(QueryAuthorityContract, unittest.TestCase):
    fixture_type = fixture.OracleSelectedRetrievalTests

    def test_closed_authority_owns_native_snapshot_without_callback_witnesses(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        expected = self.reads.closed_revision(self.grant)
        with patch.object(
            OracleUnitOfWork,
            "_native_witness",
            side_effect=AssertionError("Closed acquisition used a callback witness"),
        ):
            self.assertEqual(self.reads.closed_revision(self.grant), expected)
        self.revoke()
        with patch.object(
            OracleUnitOfWork,
            "_native_witness",
            side_effect=AssertionError("Closed acquisition used a callback witness"),
        ):
            self.assertIsNone(self.reads.closed_revision(self.grant))


@unittest.skipUnless(fixture.SQLSERVER_AVAILABLE, fixture.SQLSERVER_REQUIRED)
class SQLServerQueryAuthorityTests(QueryAuthorityContract, unittest.TestCase):
    fixture_type = fixture.SQLServerSelectedRetrievalTests
