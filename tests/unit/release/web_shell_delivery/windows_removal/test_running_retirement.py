"""Running removal composes the existing exact Windows resource handoff."""

import hashlib
import os
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import application, handoff, updates
from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.bootstrap.storage import runtime


def prefix_for(application_path, operation):
    # The native integration fixture uses an inert full-inventory coordinate;
    # native/shared registration mutation is covered by reserved_owner.ps1.
    return (
        "branespace.windows_package_retirement.v1\n"
        + operation
        + "\n"
        + "a" * 64
        + "\n"
        + str(application_path)
        + "\n"
    ).encode("utf-8")


class RunningRetirementTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.app, self.home = Path.cwd() / "fixture-application", Path.cwd() / "fixture-instance"
        self.operation = "b9e6149a-8324-4fab-aa59-037e3fe1a955"
        self.prefix = prefix_for(self.app, self.operation)
        self.digest = hashlib.sha256(self.prefix).hexdigest()
        paths = SimpleNamespace(
            home=self.home,
            directory=self.home / "service",
            update_only=self.home / "service/update-only.json",
            platform="win32",
        )
        self.consumer = SimpleNamespace(paths=paths, selection=object())
        self.snapshot = SimpleNamespace(
            _application=self.app,
            consumers=(self.consumer,),
            require_current=Mock(),
            retire=Mock(side_effect=lambda *a, **k: self.events.append("registration")),
        )
        self.owner = updates._PackageOwnerRetirement.__new__(updates._PackageOwnerRetirement)
        self.owner.snapshot, self.owner.operation, self.owner.digest = (
            self.snapshot,
            self.operation,
            self.digest,
        )
        self.owner.owner = os.getpid(), threading.get_ident()
        self.owner.custody = ExitStack()
        self.owner.group, self.owner.state, self.owner.active = None, "inspected", True
        self.owner.running = ()
        self.owner.transfers, self.owner.received, self.owner.storage = {}, {}, {}
        self.owner._transfer_gates = None
        self.owner._phase = self.phase
        self.addCleanup(self.owner.custody.close)
        self.group = Mock()
        self.group.prepare.return_value = "ready"
        self.group.stop.side_effect = lambda **k: self.events.append("stop") or "stopped"
        self.group.cancel.side_effect = lambda **k: self.events.append("cancel") or "postponed"
        self.group.observations = (
            handoff.InstanceUpdateObservation(
                self.home, self.operation, self.operation, self.digest, "stopped"
            ),
        )
        self.agent = Mock()
        self.agent.settle_retirement.side_effect = lambda s: self.events.append("idle")
        self.transfer = Mock()
        self.transfer.claim.side_effect = lambda: self.events.append("storage") or object()
        self.receipt = Mock()
        self.receipt.retire.side_effect = self.acknowledge
        self.receipt.close.side_effect = lambda: self.events.append("receipt-close")
        self.enterContext(patch.object(updates.os, "name", "nt"))
        self.enterContext(patch.object(updates, "InstanceUpdateGroup", return_value=self.group))
        self.enterContext(patch.object(management, "manager", return_value=self.agent))
        self.enterContext(patch.object(management, "_runner_active", return_value=True))
        self.enterContext(
            patch(
                "branespace.app.runtime.custody.registration_update.require_no_registration_update"
            )
        )
        self.enterContext(patch.object(runtime, "windows_storage_transfer", self.transfer_scope))
        self.enterContext(patch.object(application, "windows_update_reservation", self.reservation))
        self.receive = self.enterContext(
            patch.object(handoff, "prepare_windows_update_retirement", return_value=self.receipt)
        )
        self.enterContext(
            patch("branespace.app.runtime.desktop.files.locked", lambda p: self.scope("runner"))
        )
        self.enterContext(
            patch(
                "branespace.app.runtime.web_shell.installed_endpoints._acquire_installed_runtime_lock",
                lambda p: self.scope("runtime"),
            )
        )

    def phase(self, value):
        self.events.append(value)
        self.owner.state = value

    @contextmanager
    def scope(self, name):
        self.events.append(name)
        try:
            yield object()
        finally:
            self.events.append(name + "-close")

    @contextmanager
    def transfer_scope(self, home):
        self.assertEqual(home, self.home)
        self.events.append("admission")
        try:
            yield self.transfer
        finally:
            self.events.append("admission-close")

    @contextmanager
    def reservation(self, app, operation, digest):
        self.assertEqual((app, operation, digest), (self.app, self.operation, self.digest))
        with self.scope("reservation"):
            yield

    def acknowledge(self, *, deadline):
        self.assertGreater(deadline, updates.time.monotonic())
        self.assertIs(self.owner.received[self.home], self.receipt)
        self.events.append("acknowledge")

    def test_prepared_admission_releases_before_cancellation_reopens_intake(self):
        self.assertEqual(self.owner.prepare(), "ready")
        self.assertEqual(self.owner.transfers, {self.home: self.transfer})
        self.owner.close()
        self.assertLess(self.events.index("admission-close"), self.events.index("cancel"))
        self.group.stop.assert_not_called()
        self.snapshot.retire.assert_not_called()
        self.assertEqual(self.owner.state, "cancelled")

    def test_running_removal_retains_receipt_and_private_locks_before_registration(self):
        self.owner.prepare()
        self.owner.retire(retirement_prefix=self.prefix)
        ordered = [
            "reservation",
            "stopping",
            "stop",
            "acknowledge",
            "storage",
            "runner",
            "runtime",
            "idle",
            "retiring",
            "registration",
            "completed",
        ]
        self.assertEqual([item for item in self.events if item in ordered], ordered)
        self.snapshot.retire.assert_called_once_with(self.consumer, retirement_prefix=self.prefix)
        self.group.cancel.assert_not_called()
        self.assertNotIn("receipt-close", self.events)
        self.owner.close()
        self.assertIn("receipt-close", self.events)
        self.assertIn("admission-close", self.events)
        self.group.cancel.assert_not_called()

    def test_missing_or_changed_reservation_cannot_dispatch_stop(self):
        self.owner.prepare()
        with self.assertRaisesRegex(DesktopServiceError, "removal_incomplete"):
            self.owner.retire()
        with self.assertRaisesRegex(DesktopServiceError, "removal_incomplete"):
            self.owner.retire(retirement_prefix=self.prefix.replace(b"a" * 64, b"b" * 64))
        with (
            patch.object(
                application,
                "windows_update_reservation",
                side_effect=application.ApplicationCustodyError("fixture missing"),
            ),
            self.assertRaises(application.ApplicationCustodyError),
        ):
            self.owner.retire(retirement_prefix=self.prefix)
        self.group.stop.assert_not_called()
        self.assertEqual(self.owner.state, "prepared")
        self.owner.close()
        self.group.cancel.assert_called_once()

    def test_unconfirmed_retirement_keeps_receipt_and_cannot_cancel_or_retry(self):
        self.owner.prepare()
        self.receipt.retire.side_effect = OSError("uncertain retirement acknowledgement")
        with self.assertRaises(OSError):
            self.owner.retire(retirement_prefix=self.prefix)
        self.assertIs(self.owner.received[self.home], self.receipt)
        self.transfer.claim.assert_not_called()
        self.snapshot.retire.assert_not_called()
        self.receipt.close.assert_not_called()
        with self.assertRaisesRegex(DesktopServiceError, "removal_incomplete"):
            self.owner.retire(retirement_prefix=self.prefix)
        self.owner.close()
        self.group.stop.assert_called_once()
        self.group.cancel.assert_not_called()
        self.receipt.close.assert_called_once()
        self.assertEqual(self.owner.state, "stopping")

    def test_incomplete_stopped_inventory_never_receives_or_removes(self):
        self.owner.prepare()
        self.group.observations = ()
        with self.assertRaisesRegex(DesktopServiceError, "removal_incomplete"):
            self.owner.retire(retirement_prefix=self.prefix)
        self.receive.assert_not_called()
        self.snapshot.retire.assert_not_called()
        self.owner.close()
        self.group.cancel.assert_not_called()

    def test_partial_preparation_releases_admission_before_cancel(self):
        @contextmanager
        def failed(home):
            self.events.append("partial-admission")
            try:
                raise OSError("fixture gate unavailable")
                yield
            finally:
                self.events.append("partial-admission-close")

        with patch.object(runtime, "windows_storage_transfer", failed), self.assertRaises(OSError):
            self.owner.prepare()
        self.owner.close()
        self.assertLess(self.events.index("partial-admission-close"), self.events.index("cancel"))
        self.assertEqual(self.owner.state, "cancelled")
        self.group.stop.assert_not_called()

    def test_verified_exit_allows_bounded_scheduler_settlement_before_cleanup(self):
        self.owner.prepare()
        self.agent.settle_retirement.side_effect = [
            DesktopServiceError("service_stop_unverified"),
            None,
        ]
        with patch.object(updates.time, "sleep") as wait:
            self.owner.retire(retirement_prefix=self.prefix)
        wait.assert_called_once_with(0.1)
        self.assertEqual(self.agent.settle_retirement.call_count, 2)
        self.snapshot.retire.assert_called_once()
        self.group.stop.assert_called_once()
        self.owner.close()

    def test_changed_task_is_not_retired_or_polled_as_transient_settlement(self):
        self.owner.prepare()
        self.agent.settle_retirement.side_effect = DesktopServiceError("registration_changed")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            self.owner.retire(retirement_prefix=self.prefix)
        self.agent.settle_retirement.assert_called_once()
        self.snapshot.retire.assert_not_called()
        self.owner.close()
        self.group.cancel.assert_not_called()
