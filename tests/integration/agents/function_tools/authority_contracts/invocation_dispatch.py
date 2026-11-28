"""Dispatch-marker admission, integrity and exact-once checks on real SQLite records."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    ToolDispatchStorageBusy,
)
from branespace.app.services.agents.tools.execution.operations import ToolInvocationJournalError
from branespace.data_layer.common.transactions.phase.deferred import DeferredStorageSession
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionOutcomeUnknownError,
)


class DispatchAdmissionChecks:
    @contextmanager
    def marker_writers(self, *, refuse=0):
        # Exercise the selected adapter's translation at the FIFO before BEGIN.
        original = SQLiteUnitOfWork._writer_queue
        managers = []

        def queue(manager, **options):
            managers.append(manager)
            if len(managers) <= refuse:
                raise SQLiteWriterAdmissionTimeout("synthetic queue expiry")
            return original(manager, **options)

        with patch.object(SQLiteUnitOfWork, "_writer_queue", queue):
            yield managers

    def test_marker_retry_reacquires_presenter_and_checks_currentness_before_dispatch(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        order = []

        def guard(approval, callback):
            self.assertEqual(approval, reserved.reservation.approval)
            self.assertEqual(self.provider.connection_owner.state().active, 0)
            order.append("presenter")
            return callback()

        def require(scope, approval, *, phase):
            order.append("currentness")
            self.currentness(scope, approval, phase=phase)

        self.journal._operation_approvals = SimpleNamespace(_guard_admission=guard)
        self.journal._require_current = require
        with self.marker_writers(refuse=1) as writers:
            dispatched = self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
            self.assertEqual(len(writers), 2)
            self.assertEqual(order, ["presenter", "presenter", "currentness"])
            self.assertIsNot(writers[0], writers[1])
            with self.assertRaises(ToolInvocationJournalError):
                self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
            self.assertEqual(len(writers), 2)
        self.assertEqual(dispatched.reservation, reserved.reservation)
        self.assertEqual(dispatched.revision, reserved.revision + 1)
        self.assertEqual(self.records(), (dispatched,))

    def test_two_marker_refusals_prove_only_the_exact_seal_and_error(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        with (
            self.marker_writers(refuse=2) as writers,
            self.assertRaises(ToolDispatchStorageBusy) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        self.assertEqual(len(writers), 2)
        self.assertTrue(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertFalse(self.journal.dispatch_storage_refused(seal, ToolDispatchStorageBusy()))
        self.assertFalse(self.journal.dispatch_storage_refused(object(), caught.exception))
        self.assertEqual(self.records(), (reserved,))
        with self.marker_writers() as next_writers, self.assertRaises(ToolInvocationJournalError):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        self.assertEqual(next_writers, [])

    def test_rejected_presenter_after_refusal_never_enters_a_second_writer(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        visits = []

        def guard(approval, callback):
            visits.append(approval)
            if len(visits) == 2:
                raise ToolInvocationJournalError("presenter_cancelled")
            return callback()

        self.journal._operation_approvals = SimpleNamespace(_guard_admission=guard)
        with (
            self.marker_writers(refuse=1) as writers,
            self.assertRaisesRegex(ToolInvocationJournalError, "presenter_cancelled") as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        self.assertEqual(len(visits), 2)
        self.assertEqual(len(writers), 1)
        self.assertFalse(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))

    def test_storage_wait_that_exhausts_the_seal_budget_keeps_its_proven_reason(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)

        def guard(approval, callback):
            try:
                return callback()
            finally:
                self.monotonic_now += 3600

        self.journal._operation_approvals = SimpleNamespace(_guard_admission=guard)
        with (
            self.marker_writers(refuse=1) as writers,
            self.assertRaises(ToolDispatchStorageBusy) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        self.assertEqual(len(writers), 1)
        self.assertTrue(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))

    def test_busy_inside_marker_currentness_does_not_readmit(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        error = TransactionAdmissionBusy("nested callback")
        with (
            self.marker_writers() as writers,
            patch.object(self.journal, "_require_current", side_effect=error) as current,
            self.assertRaises(RuntimeError) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        current.assert_called_once()
        self.assertEqual(len(writers), 1)
        self.assertFalse(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))

    def test_busy_during_marker_readback_preserves_the_committed_marker(self):
        self.arrange()
        seal = self.reserve()
        error = TransactionAdmissionBusy("readback")
        with (
            self.marker_writers() as writers,
            patch.object(self.journal, "_read_record", side_effect=error) as read,
            self.assertRaises(TransactionAdmissionBusy) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        read.assert_called_once()
        self.assertEqual(len(writers), 1)
        self.assertFalse(self.journal.dispatch_storage_refused(seal, caught.exception))
        (record,) = self.records()
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        with self.assertRaisesRegex(ToolInvocationJournalError, "absence_unproven"):
            self.journal.require_not_dispatched(seal)

    def test_unconfirmed_owner_cleanup_withholds_marker_retry(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        with (
            self.marker_writers(refuse=1) as writers,
            patch.object(DeferredStorageSession, "closed_cleanup_confirmed", False),
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        self.assertEqual(len(writers), 1)
        self.assertFalse(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))

    def test_marker_requires_native_evidence_for_prebody_refusal(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        with (
            patch.object(
                DeferredStorageSession,
                "admitted_transaction",
                side_effect=TransactionAdmissionBusy(),
            ) as admission,
            self.assertRaises(TransactionError) as caught,
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        admission.assert_called_once()
        self.assertIs(type(caught.exception), TransactionError)
        self.assertIs(caught.exception.__cause__, admission.side_effect)
        self.assertFalse(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))

    def test_default_marker_stops_after_one_proven_refusal(self):
        self.arrange()
        seal = self.reserve()
        reserved = self.journal.inspect(seal)
        with (
            self.marker_writers(refuse=1) as writers,
            self.assertRaises(ToolDispatchStorageBusy) as caught,
        ):
            self.journal.mark_dispatch_started(seal)
        self.assertEqual(len(writers), 1)
        self.assertTrue(self.journal.dispatch_storage_refused(seal, caught.exception))
        self.assertEqual(self.records(), (reserved,))
