"""Personal desktop operations on native NTFS; no scheduler or Core launch."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import files, runner, windows
from branespace.bootstrap.windows.custody import WindowsBootstrapBusyError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class WindowsOperationalLogicTests(unittest.TestCase):
    def setUp(self):
        self.path = Path.cwd() / "private-service" / "state.json"
        self.directory = SimpleNamespace(read=Mock(return_value=None), publish=Mock())
        self.enterContext(
            patch.object(windows, "retained_directory", return_value=nullcontext(self.directory))
        )

    def test_existing_exact_registration_is_idempotent_but_new_bytes_need_replacement(self):
        self.directory.read.return_value = b"first"
        windows.write_bytes(self.path, b"first")
        self.directory.publish.assert_not_called()
        with self.assertRaisesRegex(files.DesktopServiceError, "^registration_changed$"):
            windows.write_bytes(self.path, b"second")
        self.directory.publish.assert_not_called()
        windows.write_bytes(self.path, b"second", replace=True)
        self.directory.publish.assert_called_once_with("state.json", b"second", 65536, replace=True)

    def test_publication_failure_does_not_retry_or_claim_success(self):
        self.directory.publish.side_effect = CoreStorageUnavailable("private details")
        with self.assertRaisesRegex(files.DesktopServiceError, "^unsafe_service_file$"):
            windows.write_bytes(self.path, b"new")
        self.directory.publish.assert_called_once_with("state.json", b"new", 65536, replace=False)
        for raw in (b"", b"x" * 65537):
            with self.assertRaisesRegex(files.DesktopServiceError, "^invalid_service_file$"):
                windows.write_bytes(self.path, raw)
        self.assertEqual(self.directory.publish.call_count, 1)

    def test_absence_does_not_hide_rejected_existing_files(self):
        with self.assertRaises(FileNotFoundError):
            windows.read_bytes(self.path)
        missing = CoreStorageUnavailable("closed")
        missing.__cause__ = FileNotFoundError("private path")
        for method in (windows.read_bytes, windows.private_directory):
            with (
                patch.object(windows, "retained_directory", side_effect=missing),
                self.assertRaises(FileNotFoundError),
            ):
                method(self.path)
            for error in (CoreStorageUnavailable("private details"), OSError("native failure")):
                with (
                    patch.object(windows, "retained_directory", side_effect=error),
                    self.assertRaisesRegex(files.DesktopServiceError, "^unsafe_service_"),
                ):
                    method(self.path)

    def test_busy_acquisition_and_operation_failure_keep_distinct_meanings(self):
        for failure, code in (
            (WindowsBootstrapBusyError("private details"), "service_busy"),
            (CoreStorageUnavailable("private details"), "unsafe_service_file"),
        ):
            with (
                patch.object(windows, "locked_directory", side_effect=failure),
                self.assertRaisesRegex(files.DesktopServiceError, "^" + code + "$"),
                windows.locked(self.path),
            ):
                self.fail("operation entered before lock custody")
        body_error = CoreStorageUnavailable("operation outcome is unknown")
        with (
            patch.object(windows, "locked_directory", return_value=nullcontext()),
            self.assertRaises(CoreStorageUnavailable) as caught,
            windows.locked(self.path),
        ):
            raise body_error
        self.assertIs(caught.exception, body_error)

    def test_windows_dispatch_never_uses_posix_file_or_lock_primitives(self):
        with (
            patch.object(files.sys, "platform", "win32"),
            patch.object(files.os, "open", side_effect=AssertionError("POSIX path reached")),
            patch.object(windows, "private_directory") as directory,
            patch.object(windows, "read_bytes", return_value=b'{"state":"stopped"}') as read,
            patch.object(windows, "write_bytes") as write,
            patch.object(windows, "locked", return_value=nullcontext()) as lock,
        ):
            files.directory(self.path.parent, private=True, create=True)
            self.assertEqual(files.read_json(self.path), {"state": "stopped"})
            files.write_bytes(self.path, b"new", replace=True)
            self.assertFalse(files.is_locked(self.path))
        directory.assert_called_once_with(self.path.parent, create=True)
        read.assert_called_once_with(self.path)
        write.assert_called_once_with(self.path, b"new", replace=True)
        lock.assert_called_once_with(self.path)


@unittest.skipUnless(os.name == "nt", "native local NTFS is required")
class WindowsOperationalNativeTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.parent / "private service"
        files.directory(self.root, private=True, create=True)
        self.path = self.root / "state.json"

    def test_private_publication_roundtrip_and_exact_registration(self):
        files.write_bytes(self.path, b'{"state":"first"}')
        files.write_bytes(self.path, b'{"state":"first"}')
        with self.assertRaisesRegex(files.DesktopServiceError, "registration_changed"):
            files.write_bytes(self.path, b'{"state":"second"}')
        self.assertEqual(files.read_json(self.path), {"state": "first"})
        files.write_bytes(self.path, b'{"state":"second"}', replace=True)
        self.assertEqual(files.read_json(self.path), {"state": "second"})
        self.assertEqual([p.name for p in self.root.iterdir()], ["state.json"])

    def test_absence_and_invalid_json_are_distinct(self):
        for path in (self.path, self.parent / "missing parent" / "state.json"):
            with self.assertRaises(FileNotFoundError):
                files.read_bytes(path)
        for raw in (b'{"a":1,"a":2}', b"[]", b"\xff"):
            files.write_bytes(self.path, raw, replace=True)
            with self.assertRaisesRegex(files.DesktopServiceError, "invalid_service_file"):
                files.read_json(self.path)
        with self.assertRaisesRegex(files.DesktopServiceError, "invalid_service_file"):
            files.write_bytes(self.path, b"x" * 65537, replace=True)
        self.path.write_bytes(b"x" * 65537)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.read_bytes(self.path)

    def test_file_and_directory_access_are_never_silently_repaired(self):
        files.write_bytes(self.path, b"{}")
        for path in (self.path, self.root):
            command = subprocess.run(
                ["icacls.exe", str(path), "/grant", "*S-1-1-0:(R)"],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(command.returncode, 0)
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_"):
                files.write_bytes(self.path, b"new", replace=True)
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_"):
                files.read_bytes(self.path)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_path"):
            files.directory(self.root, private=True, create=True)

    def test_hardlinks_streams_and_active_writer_block_replacement(self):
        files.write_bytes(self.path, b"{}")
        alias = self.root / "alias"
        os.link(self.path, alias)
        with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
            files.write_bytes(self.path, b"new", replace=True)
        alias.unlink()
        stream = Path(str(self.path) + ":hidden")
        stream.write_bytes(b"inert")
        try:
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
                files.write_bytes(self.path, b"new", replace=True)
        finally:
            stream.unlink()
        with (
            self.path.open("r+b"),
            self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"),
        ):
            files.write_bytes(self.path, b"new", replace=True)
        self.assertEqual(files.read_bytes(self.path), b"{}")

    def test_junction_ancestor_never_redirects_operational_reads(self):
        files.write_bytes(self.path, b"{}")
        alias = self.parent / "alias"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(self.root)],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaisesRegex(files.DesktopServiceError, "unsafe_service_file"):
                files.read_bytes(alias / "state.json")
        finally:
            alias.rmdir()

    def test_lock_excludes_other_process_and_retains_directory_and_lock_names(self):
        lock = self.root / "runner.lock"
        code = """from pathlib import Path
import sys
from branespace.bootstrap.windows.custody import locked_directory, WindowsBootstrapBusyError
try:
    with locked_directory(Path(sys.argv[1]), filename="runner.lock", exclusive=True, create=True):
        print("unexpected-acquisition")
        raise SystemExit(1)
except WindowsBootstrapBusyError:
    print("busy")
"""
        with files.locked(lock):
            self.assertTrue(files.is_locked(lock))
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(self.root)],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout.strip(), b"busy")
            for path in (lock, self.root):
                with self.assertRaises(OSError):
                    path.rename(path.with_name(path.name + "-moved"))
        self.assertFalse(files.is_locked(lock))

    def test_runner_records_settlement_and_recovery_latch_in_private_native_files(self):
        paths = SimpleNamespace(directory=self.root, state=self.path, platform="win32")
        selection = SimpleNamespace(require_runtime=Mock(), spec=object())

        class SettledSession:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def wait(self):
                return 0

        with (
            patch.object(runner, "load", return_value=selection),
            patch.object(runner, "start_web_shell", return_value=SettledSession()) as start,
        ):
            # The supervisor is stubbed; registration and state custody are native.
            self.assertEqual(runner.run(paths), 0)
            self.assertEqual(runner.read_state(paths)["state"], "stopped")
            self.assertEqual(len(runner.read_state(paths)["attempts"]), 1)
            start.assert_called_once()
            runner.record(paths, "needs_attention", attempts=[], reason="recovery_limit")
            self.assertEqual(runner.run(paths), 0)
            self.assertEqual(start.call_count, 1)
            self.assertEqual(runner.read_state(paths)["reason"], "recovery_limit")
        self.assertFalse(files.is_locked(self.root / "runner.lock"))
