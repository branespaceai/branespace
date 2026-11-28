"""Connection admission reports actual waits and the resources still held at timeout."""

import unittest
from contextlib import ExitStack
from contextvars import Context
from importlib.util import find_spec
from unittest.mock import Mock, patch

from branespace.data_layer.common.transactions import connections
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.unit.substrate.storage.resources.fixture import Transports


@unittest.skipUnless(find_spec("oracledb"), "requires the optional Oracle driver")
class OracleTimeoutLogTests(unittest.TestCase):
    def test_oracle_logs_all_holders_without_resolving_private_connection_details(self):
        from branespace.data_layer.oracle.database import connection

        credential = Mock(side_effect=AssertionError("Unexpected credential lookup"))
        destination = connection.OracleDestination(
            "127.0.0.1",
            1521,
            "private_service",
            "PRIVATE_USER",
            "PRIVATE_SCHEMA",
            password=credential,
            local_tcp=True,
        )
        adapter = connection.OracleConnectionOwner(destination)
        self.addCleanup(adapter.close)
        owner = adapter._owner
        now = 10.0
        self.enterContext(patch.object(connections, "monotonic", side_effect=lambda: now))
        for _ in range(4):
            slot = owner._reserve(readonly=True, confirmation=False, nonblocking=False)
            self.addCleanup(owner._release, slot)

        def advance(seconds):
            nonlocal now
            now += seconds

        with (
            self.assertLogs(connection.__name__, level="WARNING") as logs,
            patch.object(owner._condition, "wait", side_effect=advance),
            self.assertRaises(TransactionAdmissionBusy),
            adapter.lease(readonly=True),
        ):
            self.fail("A fifth root must wait")
        self.assertEqual(len(logs.records), 1)
        self.assertRegex(
            logs.records[0].getMessage(),
            r"^oracle_connection_admission_timeout operation=data_layer\.oracle\.database\.connection:\d+ "
            r"role=root wait_ms=5000 holders=\[\(role=root operation=unavailable held_ms=5000\)"
            r"(, \(role=root operation=unavailable held_ms=5000\)){3}\]$",
        )
        credential.assert_not_called()


class AdmissionDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        self.report = Mock()
        self.owner = connections.ConnectionOwner(
            binding=lambda: source.binding,
            opener=source.open,
            wait_timeout=1,
            root_capacity=2,
            on_admission_timeout=self.report,
        )
        self.addCleanup(self.owner.close)
        self.now = 10.0
        self.site = "initial"
        self.enterContext(patch.object(connections, "monotonic", side_effect=lambda: self.now))
        self.enterContext(
            patch.object(connections, "acquisition_site", side_effect=lambda: self.site)
        )

    def borrow(self, request, site, **options):
        # Each context has its own root; nested leases inherit only their request.
        self.site = site
        stack = ExitStack()
        request.run(stack.enter_context, self.owner.lease("fixture", readonly=True, **options))

        def release():
            request.run(stack.close)

        self.addCleanup(release)
        return release

    def test_root_wait_reports_live_holders_by_age_and_releases_ticket_before_notification(self):
        first = Context()
        self.borrow(first, "first")
        self.now = 11
        self.borrow(first, "released")()
        self.now = 12
        self.borrow(Context(), "independent", confirmation=True)
        self.now = 13
        self.borrow(first, "metadata")
        self.now = 14
        self.borrow(first, "check", confirmation=True)
        self.now = 15
        callback_state = []

        def observe(*_):
            callback_state.append((self.owner._condition.locked(), self.owner.state()))

        def wake_late(remaining):
            self.assertEqual(remaining, 1)
            self.now += 1.75

        self.report.side_effect = observe
        with (
            patch.object(self.owner._condition, "wait", side_effect=wake_late),
            self.assertRaises(TransactionAdmissionBusy),
        ):
            self.borrow(Context(), "waiting")

        self.report.assert_called_once_with(
            "waiting",
            "root",
            1750,
            (
                ("root", "first", 6750),
                ("standalone_confirmation", "independent", 4750),
                ("nested", "metadata", 3750),
                ("confirmation", "check", 2750),
            ),
        )
        held_lock, state = callback_state[0]
        self.assertFalse(held_lock)
        self.assertEqual((state.root_waiters, state.confirmation_waiters), (0, 0))

    def test_late_wakeup_has_empty_snapshot_and_observer_failure_preserves_admission_result(self):
        release_first = self.borrow(Context(), "first")
        release_second = self.borrow(Context(), "second")

        def release_before_wakeup(_remaining):
            release_first()
            release_second()
            self.now += 2.5

        self.report.side_effect = KeyboardInterrupt()
        with (
            patch.object(self.owner._condition, "wait", side_effect=release_before_wakeup),
            self.assertRaises(TransactionAdmissionBusy) as raised,
        ):
            self.borrow(Context(), "late", confirmation=True)
        self.assertIs(type(raised.exception), TransactionAdmissionBusy)
        self.report.assert_called_once_with("late", "standalone_confirmation", 2500, ())
        self.borrow(Context(), "later")()
        self.assertEqual(self.owner.state().active, 0)

    def test_dependent_confirmation_timeout_reports_its_own_lane(self):
        first, second = Context(), Context()
        self.borrow(first, "first")
        self.borrow(second, "second")
        self.now += 1
        self.borrow(first, "active_check", confirmation=True)

        def wake(remaining):
            self.now += remaining

        with (
            patch.object(self.owner._condition, "wait", side_effect=wake),
            self.assertRaises(TransactionAdmissionBusy),
        ):
            self.borrow(second, "waiting_check", confirmation=True)
        operation, role, elapsed, holders = self.report.call_args.args
        self.assertEqual((operation, role, elapsed), ("waiting_check", "confirmation", 1000))
        self.assertIn(("confirmation", "active_check", 1000), holders)
        self.assertEqual(self.owner.state().confirmation_waiters, 0)

    def test_nonblocking_and_full_queue_refusals_do_not_emit_timeouts(self):
        self.borrow(Context(), "first")
        self.borrow(Context(), "second")
        with self.assertRaisesRegex(TransactionAdmissionBusy, "is busy"):
            self.borrow(Context(), "probe", nonblocking=True)
        queue = self.owner._root_waiters
        queue.extend(object() for _ in range(16))
        try:
            with self.assertRaisesRegex(TransactionAdmissionBusy, "queue is full"):
                self.borrow(Context(), "full")
        finally:
            queue.clear()
        self.report.assert_not_called()

    def test_unconfigured_owner_skips_operation_lookup(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        with (
            patch.object(
                connections, "acquisition_site", side_effect=AssertionError("lookup disabled")
            ),
            source.owner.lease("fixture", readonly=True),
        ):
            self.assertEqual(source.owner.state().active, 1)
