"""Ordinary Windows removal joins the real supervisor's existing retirement."""

import hashlib
import os
import sys
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.custody import application, updates
from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import is_locked, read_json, write_bytes
from branespace.app.runtime.web_shell.installed_endpoints import (
    WebShellRuntimeAlreadyActiveError,
    _acquire_installed_runtime_lock,
    _reserve_loopback_listener,
)
from branespace.bootstrap.storage import runtime
from tests.unit.release.web_shell_delivery.windows_removal.test_running_retirement import prefix_for
from tests.unit.release.web_shell_delivery.windows_tasks.test_update_retirement import (
    UPDATE_ID,
    NativeRetirementFixture,
)


@unittest.skipUnless(os.name == "nt", "Native Windows removal is required")
class WindowsRunningRemovalNativeTests(NativeRetirementFixture):
    @contextmanager
    def participant(self, observation, digest):
        from branespace.bootstrap.windows.custody import create_private_directory

        services = self.home / "fixture-services"
        directory = services / "registered"
        create_private_directory(services)
        create_private_directory(directory)
        paths = SimpleNamespace(
            home=self.home,
            directory=directory,
            update_only=directory / "update-only.json",
            platform="win32",
        )
        consumer = SimpleNamespace(
            paths=paths, selection=object(), evidence=lambda: {"fixture": True}
        )
        snapshot = SimpleNamespace(
            _application=self.application,
            consumers=(consumer,),
            sha256="a" * 64,
            require_current=Mock(),
            retire=Mock(),
        )
        group = Mock()
        group.prepare.return_value, group.stop.return_value = "ready", "stopped"
        group.cancel.return_value, group.observations = "postponed", (observation,)
        # These seams describe already-settled inert children and an inert private
        # inventory. The source lifetime, pipe peer, listeners, locks, reservation
        # and private journal are real. Actual task/record deletion is separately
        # exercised by reserved_owner.ps1, not claimed by this fixture.
        with (
            patch.object(updates, "InstanceUpdateGroup", return_value=group),
            patch.object(management, "_runner_active", return_value=True),
            patch.object(management, "manager") as manager,
        ):
            owner = updates._PackageOwnerRetirement(paths, snapshot, UPDATE_ID, digest)
            try:
                yield owner, group, manager.return_value, consumer
            finally:
                owner.close()

    def test_running_owner_retains_resources_until_registration_cleanup_completes(self):
        prefix = prefix_for(self.application, UPDATE_ID)
        digest = hashlib.sha256(prefix).hexdigest()
        with self.source(digest) as (source, observation, ports):
            sentinel = self.home / "physical-file.fixture"
            write_bytes(sentinel, b"preserved physical file")
            # The source's persisted installation metadata is also kept unchanged.
            from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

            original = load_installed_runtime_metadata(self.home)
            with self.participant(observation, digest) as (owner, group, agent, consumer):

                def retire_exact(item, *, retirement_prefix):
                    self.assertIs(item, consumer)
                    self.assertEqual(retirement_prefix, prefix)
                    self.assertEqual(source.poll(), 0)
                    self.assertEqual(owner.received[self.home].state, "retired")
                    runtime.require_storage_maintenance(owner.storage[self.home], self.home)
                    self.assertTrue(is_locked(consumer.paths.directory / "runner.lock"))
                    with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                        _acquire_installed_runtime_lock(self.home)
                    for port in ports:
                        with self.assertRaises(OSError):
                            _reserve_loopback_listener(port)
                    self.assertEqual(sentinel.read_bytes(), b"preserved physical file")
                    self.assertEqual(load_installed_runtime_metadata(self.home), original)

                owner.snapshot.retire.side_effect = retire_exact
                self.assertEqual(owner.prepare(), "ready")
                self.assertIsNone(source.poll())
                owner.retire(retirement_prefix=prefix)
                owner.snapshot.retire.assert_called_once()
                agent.settle_retirement.assert_called_once_with(consumer.selection)
                group.cancel.assert_not_called()
                self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "completed")
                output, error = source.communicate(timeout=3)
                self.assertEqual(
                    (source.returncode, output.strip(), error), (0, "source-released", "")
                )
            self.assertFalse(is_locked(consumer.paths.directory / "runner.lock"))
            with runtime.personal_storage_maintenance(self.home, require_existing=True) as proof:
                runtime.require_storage_maintenance(proof, self.home)
            for port in ports:
                with _reserve_loopback_listener(port):
                    pass
            self.assertFalse((self.home / "data/branespace.sqlite3").exists())

    def test_cancellation_reopens_storage_admission_before_reopening_intake(self):
        from branespace.bootstrap.windows.custody import WindowsBootstrapBusyError

        digest = hashlib.sha256(prefix_for(self.application, UPDATE_ID)).hexdigest()
        with (
            self.source(digest) as (source, observation, ports),
            self.participant(observation, digest) as (owner, group, _agent, _consumer),
        ):
            self.assertEqual(owner.prepare(), "ready")
            with (
                self.assertRaises(WindowsBootstrapBusyError),
                runtime.personal_storage_runtime(self.home, require_existing=True),
            ):
                self.fail("Admission was not retained during removal preparation")

            def cancel(**kwargs):
                with runtime.personal_storage_runtime(self.home, require_existing=True):
                    pass
                self.assertIsNone(source.poll())
                return "postponed"

            group.cancel.side_effect = cancel
            owner.close()
            group.cancel.assert_called_once()
            group.stop.assert_not_called()
            owner.snapshot.retire.assert_not_called()
            self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "cancelled")
            for port in ports:
                with self.assertRaises(OSError):
                    _reserve_loopback_listener(port)

    def test_wrong_native_reservation_preserves_supervisor_and_registration(self):
        prefix = prefix_for(self.application, UPDATE_ID).replace(b"a" * 64, b"b" * 64)
        digest = hashlib.sha256(prefix).hexdigest()
        with (
            self.source(digest) as (source, observation, _ports),
            self.participant(observation, digest) as (owner, group, _agent, _consumer),
        ):
            self.assertEqual(owner.prepare(), "ready")
            with self.assertRaises(application.ApplicationCustodyError):
                owner.retire(retirement_prefix=prefix)
            self.assertIsNone(source.poll())
            self.assertEqual(read_json(owner.attempt / "state.json")["phase"], "prepared")
            group.stop.assert_not_called()
            owner.snapshot.retire.assert_not_called()
            owner.close()
            group.cancel.assert_called_once()


def exercise_native_running_removal(app):
    with patch.object(WindowsRunningRemovalNativeTests, "application", app):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsRunningRemovalNativeTests)
        expected = suite.countTestCases()
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
        if result.testsRun != expected or result.skipped or not result.wasSuccessful():
            raise AssertionError("Native Windows running removal checks did not pass")
