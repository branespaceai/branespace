"""Closed native removal framing binds private work and terminal settlement."""

import hashlib
import io
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import application_guard, registrations, updates
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import DesktopServiceError
from tests.unit.release.web_shell_delivery.windows_removal.test_running_retirement import prefix_for


def packet(body):
    return len(body).to_bytes(4, "big") + body


def frames(raw):
    values = []
    while raw:
        size = int.from_bytes(raw[:4], "big")
        values.append(raw[4 : 4 + size])
        raw = raw[4 + size :]
    return values


class WindowsRemovalProtocolTests(unittest.TestCase):
    def setUp(self):
        self.app = Path.cwd() / "fixture-application"
        self.operation = "b9e6149a-8324-4fab-aa59-037e3fe1a955"
        self.prefix = prefix_for(self.app, self.operation)
        self.raw = self.prefix + b"inert-owned-records\n"
        self.digest = hashlib.sha256(self.raw).hexdigest().encode("ascii")
        self.selection = hashlib.sha256(self.prefix).hexdigest()
        self.events = []
        self.anchor, self.snapshot, self.records = object(), object(), (b"owned",)
        self.parse = self.enterContext(
            patch.object(
                registrations, "_package_owner_records", return_value=(self.anchor, self.records)
            )
        )
        self.enterContext(patch.object(windows, "user_sid", return_value="fixture-owner"))
        self.enterContext(
            patch.object(registrations, "registered_package_consumers", self.inventory)
        )
        self.owner = SimpleNamespace(state="inspected", active=True)
        self.owner.prepare = Mock(side_effect=self.prepare)
        self.owner.retire = Mock(side_effect=self.retire)
        self.owner.close = Mock(side_effect=self.close)
        self.create = self.enterContext(
            patch.object(updates, "_PackageOwnerRetirement", return_value=self.owner)
        )

    @contextmanager
    def inventory(self, anchor, app, records):
        self.assertEqual((anchor, app, records), (self.anchor, self.app, self.records))
        self.events.append("inventory-open")
        try:
            yield self.snapshot
        finally:
            self.events.append("inventory-close")

    def prepare(self):
        if self.owner.state != "inspected":
            raise DesktopServiceError("removal_incomplete")
        self.owner.state = "prepared"
        return "ready"

    def retire(self, *, retirement_prefix):
        self.assertEqual(retirement_prefix, self.prefix)
        if self.owner.state != "prepared":
            raise DesktopServiceError("removal_incomplete")
        self.owner.state = "completed"

    def close(self):
        if self.owner.active:
            self.events.append("private-close")
            self.owner.active = False

    def run_request(self, commands, *, raw=None, binding=None):
        source = io.BytesIO(
            packet(self.raw if raw is None else raw)
            + b"".join(
                packet(command + b"\n" + (binding or self.digest) + b"\n") for command in commands
            )
        )
        target = io.BytesIO()
        write = target.write

        def observe(data):
            if b"completed\n" in data or b"cancelled\n" in data:
                self.assertIn("private-close", self.events)
                self.assertIn("inventory-close", self.events)
            return write(data)

        with patch.object(target, "write", side_effect=observe):
            result = updates._windows_retirement_session(source, target, self.app, self.operation)
        return result, frames(target.getvalue())

    def test_success_requires_exact_binding_and_closes_private_custody_before_reply(self):
        result, observed = self.run_request([b"prepare", b"retire"])
        self.assertEqual(result, 0)
        self.assertEqual(
            observed,
            [
                phase + b"\n" + self.digest + b"\n"
                for phase in (b"inspected", b"ready", b"completed")
            ],
        )
        self.create.assert_called_once_with(
            self.anchor, self.snapshot, self.operation, self.selection
        )
        self.owner.retire.assert_called_once_with(retirement_prefix=self.prefix)

    def test_prepared_cancellation_never_dispatches_retirement(self):
        result, observed = self.run_request([b"prepare", b"cancel"])
        self.assertEqual(result, 0)
        self.assertEqual(observed[-1], b"cancelled\n" + self.digest + b"\n")
        self.owner.retire.assert_not_called()

    def test_wrong_binding_fails_before_preparation(self):
        result, observed = self.run_request([b"prepare"], binding=b"b" * 64)
        self.assertEqual(result, 1)
        self.assertEqual(observed[-1], b"unavailable\n" + self.digest + b"\n")
        self.owner.prepare.assert_not_called()
        self.owner.retire.assert_not_called()

    def test_eof_after_preparation_releases_scope_without_reporting_completion(self):
        result, observed = self.run_request([b"prepare"])
        self.assertEqual(result, 1)
        self.assertIn("private-close", self.events)
        self.assertEqual(observed[-1], b"unavailable\n" + self.digest + b"\n")
        self.owner.retire.assert_not_called()

    def test_new_phase_and_retirement_before_preparation_are_refused(self):
        for command in (b"stop", b"publish", b"complete", b"admit", b"retire"):
            with self.subTest(command=command):
                self.owner.state, self.owner.active = "inspected", True
                result, observed = self.run_request([command])
                self.assertEqual(result, 1)
                self.assertEqual(observed[-1], b"unavailable\n" + self.digest + b"\n")

    def test_changed_application_operation_or_purpose_never_reads_private_inventory(self):
        for raw in (
            self.raw.replace(str(self.app).encode(), b"different-application"),
            self.raw.replace(self.operation.encode(), b"c9e6149a-8324-4fab-aa59-037e3fe1a955"),
            self.raw.replace(b"package_retirement", b"package_preparation"),
        ):
            with self.subTest(raw=raw):
                self.parse.reset_mock()
                result, _observed = self.run_request([], raw=raw)
                self.assertEqual(result, 1)
                self.parse.assert_not_called()

    def test_request_limit_and_owner_count_are_closed(self):
        for raw in (b"", b"a" * 65537):
            with self.assertRaises(DesktopServiceError):
                application_guard.windows_retirement_request(raw, self.operation, self.app)
        self.parse.return_value = (self.anchor, (b"owned",) * 65)
        with self.assertRaises(DesktopServiceError):
            application_guard.windows_retirement_request(self.raw, self.operation, self.app)
