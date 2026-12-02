"""Reservation-bound cleanup keeps task/data mutation behind native proof."""

import hashlib
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import application, registrations
from branespace.app.runtime.custody.application_guard import windows_retirement_prefix
from branespace.app.runtime.desktop import management, windows
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import ServicePaths


class ReservedRetirementTests(unittest.TestCase):
    def setUp(self):
        self.app = Path("/shared/Branespace")
        self.operation = "12345678-1234-1234-1234-123456789abc"
        self.prefix = (
            "branespace.windows_package_retirement.v1\n"
            + self.operation
            + "\n"
            + "a" * 64
            + "\n"
            + str(self.app)
            + "\n"
        ).encode()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = ServicePaths(
            home=root / "instance",
            user_home=root / "user",
            platform="win32",
            local_state_home=root / "local",
        )
        self.paths.directory.mkdir(mode=0o700, parents=True)
        self.sid = "S-1-5-21-111-222-333-1001"
        self.facts = (
            "branespace.windows_package_consumer.v1",
            self.sid,
            self.paths.label,
            self.operation,
            "c" * 64,
            "d" * 64,
        )
        self.enterContext(patch.object(windows, "user_sid", return_value=self.sid))
        self.enterContext(
            patch.object(
                windows, "_native_paths", return_value=(None, None, Path("/Windows/System32"))
            )
        )
        self.enterContext(
            patch.object(registrations, "_registration_facts", return_value=self.facts)
        )
        self.child = self.enterContext(patch.object(subprocess, "run"))
        self.child.return_value = subprocess.CompletedProcess([], 0, b"1\n")
        self.client = registrations.SharedPackageRegistration(
            self.app / "bin/Branespace.exe", self.paths, object(), retirement_prefix=self.prefix
        )

    def test_prefix_binds_only_removal_and_exact_application(self):
        self.assertEqual(
            windows_retirement_prefix(self.prefix, self.app),
            (
                self.operation,
                hashlib.sha256(self.prefix).hexdigest(),
            ),
        )
        invalid = (
            b"",
            b"x" * 8192,
            self.prefix[:-1],
            self.prefix + b"extra\n",
            self.prefix.replace(b"retirement", b"preparation"),
            self.prefix.replace(self.operation.encode(), b"bad-id"),
            self.prefix.replace(b"a" * 64, b"A" * 64),
            self.prefix.replace(str(self.app).encode(), b"/another/app"),
            self.prefix.replace(str(self.app).encode(), b"/shared/Brane\x00space"),
        )
        for raw in invalid:
            with (
                self.subTest(raw=raw),
                self.assertRaisesRegex(DesktopServiceError, "invalid_application_retirement"),
            ):
                windows_retirement_prefix(raw, self.app)
        self.child.assert_not_called()

    def test_only_two_exact_native_transitions_without_owner_or_observe(self):
        self.child.assert_not_called()
        self.client.retire()
        self.client.remove_retired()
        active, retired = self.client._record("active"), self.client._record("retiring")
        for invocation, before, after in zip(
            self.child.call_args_list, (active, retired), (retired, b""), strict=True
        ):
            self.assertEqual(
                invocation.args[0],
                [
                    str(self.app / "bin/Branespace.exe"),
                    "--branespace-package-consumers",
                    "retire-reserved",
                    str(len(self.prefix)),
                    str(len(before)),
                    str(len(after)),
                ],
            )
            self.assertEqual(invocation.kwargs["input"], self.prefix + before + after)
        self.child.reset_mock()
        for before, after in ((None, "preparing"), ("active", None), ("retiring", "active")):
            with self.assertRaisesRegex(DesktopServiceError, "invalid_application_retirement"):
                self.client._change(before, after)
        self.child.assert_not_called()

    def removal(self, *, fail_custody=False, fail_transition=0):
        events = []
        held = False

        @contextmanager
        def proof(app, operation, digest):
            nonlocal held
            self.assertEqual(
                (app, operation, digest),
                (self.app, self.operation, hashlib.sha256(self.prefix).hexdigest()),
            )
            if fail_custody:
                raise application.ApplicationCustodyError("missing reservation")
            held = True
            events.append("held")
            try:
                yield
            finally:
                held = False
                events.append("released")

        def event(name):
            self.assertTrue(held)
            events.append(name)

        count = 0

        def native(*args, **kwargs):
            nonlocal count
            event("native")
            count += 1
            if count == fail_transition:
                raise subprocess.TimeoutExpired("fixture native command", 15)
            return subprocess.CompletedProcess([], 0, b"1\n")

        self.child.side_effect = native
        self.enterContext(patch.object(application, "windows_update_reservation", proof))
        self.enterContext(patch.object(management, "require_no_registration_update"))
        self.enterContext(patch.object(management, "load", return_value=object()))
        self.enterContext(
            patch.object(
                registrations.SharedPackageRegistration, "for_selection", return_value=self.client
            )
        )
        self.enterContext(
            patch.object(management, "record", side_effect=lambda *_a, **_k: event("journal"))
        )
        task = Mock()
        task.remove.side_effect = lambda: event("task")
        self.enterContext(patch.object(management, "manager", return_value=task))
        self.enterContext(
            patch.object(management, "remove_file", side_effect=lambda path: event(path.name))
        )
        return events

    def test_protected_hold_spans_public_task_and_private_removal(self):
        events = self.removal()
        management._remove_registration(self.paths, retirement_prefix=self.prefix)
        self.assertEqual(
            events,
            [
                "held",
                "journal",
                "native",
                "task",
                "native",
                "selection.json",
                "update-only.json",
                "state.json",
                "released",
            ],
        )

    def test_missing_reservation_changes_nothing(self):
        events = self.removal(fail_custody=True)
        with self.assertRaises(application.ApplicationCustodyError):
            management._remove_registration(self.paths, retirement_prefix=self.prefix)
        self.assertEqual(events, [])
        self.child.assert_not_called()

    def test_uncertain_first_write_keeps_task_and_private_records(self):
        events = self.removal(fail_transition=1)
        with self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"):
            management._remove_registration(self.paths, retirement_prefix=self.prefix)
        self.assertEqual(events, ["held", "journal", "native", "released"])
        self.child.assert_called_once()

    def test_uncertain_final_write_keeps_private_recovery_records(self):
        events = self.removal(fail_transition=2)
        with self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"):
            management._remove_registration(self.paths, retirement_prefix=self.prefix)
        self.assertEqual(events, ["held", "journal", "native", "task", "native", "released"])
        self.assertEqual(self.child.call_count, 2)
