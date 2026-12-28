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
