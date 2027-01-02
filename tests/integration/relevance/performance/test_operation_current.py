"""Actual SQLite acquisition costs and exact authority dependency fences."""

import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.data_layer.common.relevance.current.phase import (
    projection_operation_session as projection_operation_session,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.maintenance import test_generation_currentness as fixture
from tests.integration.relevance.maintenance._fixtures import metadata

from .meter import measure_vm_steps


class SQLiteProjectionCurrentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.HostProjectionRecoveryCurrentnessTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        # A canonical scoped grant is sufficient for the storage-facts test;
        # authorization decisions remain with the maintenance semantic owner.
        self.payload = {"schema_version": 1, "fixture": "closed-operation-facts"}
        self.grant = relevance_host_projection_maintenance_grant(
            authority_scope_digest=scoped_authority_scope_digest(self.payload),
        )
        with patch.object(
            fixture,
            "metadata",
            side_effect=lambda generation: metadata(
                generation,
                maintenance_authority_scope_digest=self.grant.authority_scope_digest,
            ),
        ):
            self.record = self.fixture._open_unresolved_operation()
        self.storage = self.fixture.storage
        self.request = ProjectionOperationCurrentRequest(self.record, "execute", self.grant)
        self._permission("grant")

    def _permission(self, operation):
        with self.storage.provider.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            return getattr(service, operation + "_in_current_transaction")(
                **asdict(self.grant),
                scope=scope,
                actor_id="fixture",
                **({"authority_scope": self.payload} if operation == "grant" else {}),
            )

    def _transition(self, session, scope, state):
        record = self.record
        # Settle the fixture's synthetic failed dispatch before cancellation;
        # native guards correctly forbid terminalizing an in-flight Job alone.
        session.relevance_projections.invalidate_after_terminal_provider_outcome(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=record.lifecycle_state,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            expected_inflight_operation=record.inflight_operation,
            terminal_provider_outcome="not_committed",
            terminal_provider_outcome_digest="sha256:" + "b" * 64,
            now="2026-10-30T12:00:00.000Z",
        )
        RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session.transactions
        ).transition_job_in_current_transaction(
            scope=scope,
            job_id=self.record.job_id,
            state=state,
            actor_id="fixture",
        )

    def test_changed_writer_dependency_rolls_back(self):
        with (
            self.assertRaises(CoreStorageUnavailable),
            self.storage.provider.projection_operation_session(
                self.request,
                expected_history=self.storage.history,
            ) as (session, scope, current),
        ):
            self._transition(session, scope, JobState.CANCELLED)
            self.assertEqual(current.refresh().job.state, JobState.CANCELLED)
        with self.storage.read_operation(self.request) as selected:
            self.assertEqual(selected.current_operation.read().job.state, JobState.RUNNING)

    def _use_selected_retention(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        selected = self.enterContext(select_core_storage(self.fixture.home))
        provider = selected.conversation_storage()
        self.assertIsNotNone(provider.expected_revision)
        self.storage = RelevanceProjectionStorage(self.fixture.home, storage_provider=provider)

    def test_unconfirmed_native_cleanup_withholds_operation_read_and_write(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        self._use_selected_retention()
        provider = self.storage.provider
        native = type(provider).phase_session
        finished = []

        @contextmanager
        def unconfirmed(selected, **options):
            with native(selected, **options) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
            finished.append(options["readonly"])

        with patch.object(type(provider), "phase_session", unconfirmed):
            for readonly, error in (
                (True, CoreStorageUnavailable),
                (False, TransactionOutcomeUnknownError),
            ):
                with (
                    self.subTest(readonly=readonly),
                    self.assertRaises(error),
                    provider.projection_operation_session(
                        self.request, readonly=readonly, expected_history=self.storage.history
                    ) as (_, _, observed),
                ):
                    self.assertEqual(observed.read().job.state, JobState.RUNNING)
        self.assertEqual(finished, [True, False])

    def test_selected_revoked_fact_and_recovery_are_cold_and_warm_equivalent(self):
        self._use_selected_retention()
        self._permission("revoke")
        with self.storage.read_operation(self.request) as selected:
            expected = selected.current_operation.read()
            self.assertEqual(expected.grant.status.value, "revoked")
        with self.storage.read_operation(self.request) as selected:
            self.assertEqual(selected.current_operation.read(), expected)
        recovery = ProjectionOperationCurrentRequest(self.record, "recover_receipt")
        for _ in range(2):
            with self.storage.read_operation(recovery) as selected:
                self.assertIsNone(selected.current_operation.read().grant)

    def test_only_closed_exact_grant_confirmation_replaces_release_read(self):
        self._use_selected_retention()
        from branespace.app.services.relevance.maintenance.authorization import (
            MaintenanceAuthorizationRead,
        )

        with self.storage.read_operation(self.request) as selected:
            exact = MaintenanceAuthorizationRead(selected, self.grant)
            foreign = MaintenanceAuthorizationRead(
                selected,
                replace(self.grant, authority_scope_digest="sha256:" + "a" * 64),
            )
        self.assertTrue(exact.confirmed_at_release())
        self.assertFalse(exact.confirmed_at_release())
        self.assertFalse(foreign.confirmed_at_release())


class SQLiteAdmissionWorkTests(unittest.TestCase):
    def test_current_admission_work_does_not_scan_prior_history_receipts(self):
        from branespace.data_layer.sqlite.runtime.history import read_current_admission
        from tests.integration.substrate.restore.native.test_history import (
            SQLiteStorageHistoryTests,
        )

        history_fixture = SQLiteStorageHistoryTests("runTest")
        history_fixture.setUp()
        self.addCleanup(history_fixture.doCleanups)
        history = history_fixture.enroll()

        def measure():
            with history_fixture.transactions.transaction():
                current, steps = measure_vm_steps(
                    history_fixture.connection,
                    lambda: read_current_admission(
                        history_fixture.connection, expected_history=history
                    ),
                )
            self.assertEqual(current.history, history)
            return steps

        for _ in range(32):
            history = history_fixture.publish_next(history)
        before = measure()
        for _ in range(480):
            history = history_fixture.publish_next(history)
        self.assertLessEqual(measure(), before + 64)


if __name__ == "__main__":
    unittest.main()
