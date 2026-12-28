"""Actual filesystem exclusion across the public runtime composition entrypoints."""

import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli import main as cli
from branespace.app.server.application import main as server
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    RUNTIME_LOCK_FILENAME,
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
    resume_native_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class RuntimeStorageAdmissionTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.home = ensure_home(Path(root).resolve() / "home")

    def assert_runtime_held(self):
        with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(self.home):
            self.fail("maintenance overlapped a running Core")
        with personal_storage_runtime(self.home):
            pass

    def assert_runtime_released(self):
        with personal_storage_maintenance(self.home):
            pass

    def test_recovery_cannot_create_missing_runtime_guard(self):
        guard = self.home / "config" / RUNTIME_LOCK_FILENAME
        for enter in (personal_storage_runtime, personal_storage_maintenance):
            with self.subTest(enter=enter.__name__):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home, require_existing=True),
                ):
                    self.fail("recovery admitted without a preexisting runtime guard")
                self.assertFalse(guard.exists())

    def test_server_excludes_maintenance_through_composition_and_serve(self):
        phases = []

        def compose(**_kwargs):
            self.assert_runtime_held()
            phases.append("compose")
            return SimpleNamespace(state=SimpleNamespace())

        def serve(**_kwargs):
            self.assert_runtime_held()
            phases.append("serve")

        with (
            patch.object(server, "create_server_app", side_effect=compose),
            patch.object(server, "_run_uvicorn", side_effect=serve),
        ):
            self.assertEqual(server.run_server(app_home=self.home), 0)
        self.assertEqual(phases, ["compose", "serve"])
        self.assert_runtime_released()

    def test_native_setup_restart_accepts_its_own_launcher_bookkeeping(self):
        from uuid import uuid4

        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.runtime.web_shell.development_binding import (
            prepare_development_shell_binding,
        )
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        def launch(**kwargs):
            self.assertTrue(kwargs["storage_setup"])
            lock = _acquire_installed_runtime_lock(self.home)
            try:
                prepare_development_shell_binding(
                    app_home=self.home, shell_url="http://127.0.0.1:5173/"
                )
                owner = StorageSetupOwner(self.home, generation_id=str(uuid4()))
                try:
                    self.assertEqual(owner.inspect()["state"], "blank")
                finally:
                    owner.close()
            finally:
                lock.close()
            return 0

        args = ["serve", "--home", str(self.home), "--shell-url", "http://127.0.0.1:5173/"]
        with (
            patch.object(cli, "run_server", side_effect=launch) as run,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(run.call_count, 2)
        self.assertFalse(any((self.home / "data").iterdir()))
        self.assertFalse((self.home / "config" / "core-storage.json").exists())

    def test_interrupted_home_requires_explicit_native_setup_selection(self):
        (self.home / "config" / "interrupted-intent").write_text("synthetic")
        arguments = ["serve", "--home", str(self.home), "--shell-url", "http://127.0.0.1:5173/"]
        with (
            patch.object(cli, "run_server", return_value=0) as run,
            redirect_stderr(StringIO()),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main(arguments), 1)
            run.assert_not_called()
            self.assertEqual(cli.main([*arguments, "--storage-setup"]), 0)
            self.assertTrue(run.call_args.kwargs["storage_setup"])
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())

    def test_setup_flag_without_native_shell_cannot_launch(self):
        with patch.object(cli, "run_server") as run, redirect_stderr(StringIO()):
            self.assertEqual(cli.main(["serve", "--home", str(self.home), "--storage-setup"]), 1)
            run.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_update_cannot_upgrade_while_an_existing_reader_is_live(self):
        with personal_storage_runtime(self.home) as custody:
            with personal_storage_runtime(self.home), self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
            # Failed conversion must restore shared custody before admitting
            # any new process, including when the OS released the old lock.
            self.assert_runtime_held()
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_changed_admission_inode_refuses_conversion_and_preserves_runtime_lock(self):
        from branespace.bootstrap.storage.runtime import RUNTIME_ADMISSION_FILENAME

        with personal_storage_runtime(self.home) as custody:
            admission = self.home / "config" / RUNTIME_ADMISSION_FILENAME
            admission.rename(admission.with_suffix(".retained"))
            admission.touch(mode=0o600)
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
            self.assert_runtime_held()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_failed_native_export_after_upgrade_keeps_exclusion(self):
        with personal_storage_runtime(self.home) as custody:
            with (
                patch("os.dup", side_effect=OSError("synthetic descriptor exhaustion")),
                self.assertRaises(CoreStorageUnavailable),
            ):
                custody.duplicate_native_update_handles()
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home),
                ):
                    self.fail("export failure released storage exclusion")
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_failed_conversion_and_lock_recovery_keep_admission_closed(self):
        import fcntl

        original = fcntl.flock
        with personal_storage_runtime(self.home) as custody:

            def fail_conversion(descriptor, mode):
                if descriptor == custody._descriptor:
                    original(descriptor, fcntl.LOCK_UN)
                    raise OSError("synthetic lock failure")
                return original(descriptor, mode)

            with (
                patch.object(fcntl, "flock", side_effect=fail_conversion),
                self.assertRaises(CoreStorageUnavailable),
            ):
                custody.duplicate_native_update_handles()
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home),
                ):
                    self.fail("uncertain conversion released the admission interlock")
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        self.assert_runtime_released()

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_unheld_handle_cannot_claim_another_descriptions_exclusive_lock(self):
        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        other = os.open(self.home / "config" / RUNTIME_LOCK_FILENAME, os.O_RDWR | os.O_CLOEXEC)
        try:
            with (
                self.assertRaises(CoreStorageUnavailable),
                borrow_native_storage_maintenance(self.home, directory=directory, descriptor=other),
            ):
                self.fail("receiver claimed another open description's lock")
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                custody.require(self.home)
        finally:
            os.close(other)
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_borrowed_token_revalidates_lock_identity_and_thread_on_use(self):
        from concurrent.futures import ThreadPoolExecutor

        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                custody.require(self.home)
                with self.assertRaises(CoreStorageUnavailable):
                    custody.require(self.home.parent)
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    pool.submit(custody.require, self.home).result(timeout=5)
                guard = self.home / "config" / RUNTIME_LOCK_FILENAME
                guard.rename(guard.with_suffix(".retained"))
                guard.touch(mode=0o600)
                with self.assertRaises(CoreStorageUnavailable):
                    custody.require(self.home)
            with self.assertRaises(CoreStorageUnavailable):
                custody.require(self.home)
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_failed_native_resume_reasserts_exclusive_custody_without_retry(self):
        import fcntl

        from branespace.bootstrap.storage.runtime import StorageRuntimeCustody

        resume = StorageRuntimeCustody._resume_after_native_update
        flock = fcntl.flock
        attempts = []

        def guarded_resume(custody):
            def conversion(descriptor, mode):
                if descriptor == custody._descriptor and mode == fcntl.LOCK_SH | fcntl.LOCK_NB:
                    flock(descriptor, fcntl.LOCK_UN)
                    attempts.append("failed")
                    raise OSError("synthetic downward conversion failure")
                return flock(descriptor, mode)

            with patch.object(fcntl, "flock", side_effect=conversion):
                resume(custody)

        with personal_storage_runtime(self.home) as original:
            directory, descriptor = original.duplicate_native_update_handles()
        try:
            with (
                patch.object(StorageRuntimeCustody, "_resume_after_native_update", guarded_resume),
                self.assertRaises(CoreStorageUnavailable),
                resume_native_storage_runtime(
                    self.home, directory=directory, descriptor=descriptor
                ),
            ):
                self.fail("failed conversion admitted a runtime")
            self.assertEqual(attempts, ["failed"])
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as retained:
                retained.require(self.home)
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_installed_native_receiver_cannot_promote_a_shared_lock(self):
        import fcntl

        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
            _borrow_native_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellLaunchError

        with _acquire_installed_runtime_lock(self.home) as owner:
            descriptor = owner.duplicate_native_handle()
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                with self.assertRaises(WebShellLaunchError):
                    _borrow_native_installed_runtime_lock(self.home, descriptor)
                probe = os.open(self.home / "config" / "installed-runtime.lock", os.O_RDWR)
                try:
                    fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
                finally:
                    os.close(probe)
            finally:
                os.close(descriptor)
