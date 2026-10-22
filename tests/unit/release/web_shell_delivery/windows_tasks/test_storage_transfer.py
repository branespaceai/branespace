"""Windows update admission across separate ordinary processes, without a DB."""

import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import branespace
from branespace.bootstrap.storage import runtime
from branespace.bootstrap.windows import custody
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class WindowsStorageTransferLogicTests(unittest.TestCase):
    def setUp(self):
        self.home = Path.cwd() / "synthetic-private-home"
        self.locks, self.files = {}, set()
        self.enterContext(patch.object(runtime, "os", SimpleNamespace(name="nt", getpid=os.getpid)))
        self.enterContext(patch.object(custody, "locked_directory", self.lock))

    @contextmanager
    def lock(self, path, *, filename, exclusive, create=False):
        key = path, filename
        if key not in self.files and not create:
            raise CoreStorageUnavailable("missing fixture gate")
        self.files.add(key)
        held = self.locks.setdefault(key, [])
        if held and (exclusive or any(held)):
            raise custody.WindowsBootstrapBusyError("busy fixture gate")
        held.append(exclusive)
        active = True

        def require():
            if not active:
                raise CoreStorageUnavailable("released fixture gate")

        try:
            yield SimpleNamespace(require=require)
        finally:
            active = False
            held.remove(exclusive)

    def test_existing_reader_can_release_and_updater_claims_without_opening_admission(self):
        with ExitStack() as old:
            old.enter_context(runtime.personal_storage_runtime(self.home))
            with runtime.windows_storage_transfer(self.home) as transfer:
                for operation in (
                    runtime.personal_storage_runtime,
                    runtime.personal_storage_maintenance,
                ):
                    with self.assertRaises(CoreStorageUnavailable), operation(self.home):
                        self.fail("reservation admitted a competing operation")
                old.close()
                for operation in (
                    runtime.personal_storage_runtime,
                    runtime.personal_storage_maintenance,
                ):
                    with self.assertRaises(CoreStorageUnavailable), operation(self.home):
                        self.fail("old-reader exit opened an admission gap")
                proof = transfer.claim()
                runtime.require_storage_maintenance(proof, self.home)
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
            with self.assertRaises(CoreStorageUnavailable):
                runtime.require_storage_maintenance(proof, self.home)
        with runtime.personal_storage_runtime(self.home):
            pass
        with runtime.personal_storage_maintenance(self.home):
            pass

    def test_busy_claim_is_not_replayed_and_retains_reservation_until_scope_exit(self):
        with ExitStack() as old:
            old.enter_context(runtime.personal_storage_runtime(self.home))
            with runtime.windows_storage_transfer(self.home) as transfer:
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
                old.close()
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    runtime.personal_storage_runtime(self.home),
                ):
                    self.fail("failed claim released admission")
        with runtime.personal_storage_maintenance(self.home):
            pass

    def test_recovery_and_transfer_do_not_create_missing_admission_gate(self):
        for operation in (runtime.personal_storage_runtime, runtime.personal_storage_maintenance):
            with (
                self.assertRaises(CoreStorageUnavailable),
                operation(self.home, require_existing=True),
            ):
                self.fail("recovery created missing gate")
        with self.assertRaises(CoreStorageUnavailable), runtime.windows_storage_transfer(self.home):
            self.fail("transfer created missing gate")
        self.assertFalse(self.files)

    def test_foreign_thread_cannot_claim_or_release_the_reservation(self):
        with runtime.personal_storage_runtime(self.home):
            pass
        with runtime.windows_storage_transfer(self.home) as transfer:
            errors = []

            def foreign():
                for operation in (transfer.claim, transfer.close):
                    try:
                        operation()
                    except CoreStorageUnavailable:
                        errors.append("refused")

            thread = threading.Thread(target=foreign)
            thread.start()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, ["refused", "refused"])
            proof = transfer.claim()
            runtime.require_storage_maintenance(proof, self.home)

    def test_restart_receiver_reserves_admission_before_updater_yields_storage(self):
        with runtime.personal_storage_runtime(self.home):
            pass
        with runtime.windows_storage_transfer(self.home) as sender:
            proof = sender.claim()
            sender.offer_runtime()
            with self.assertRaisesRegex(CoreStorageUnavailable, "not reserved"):
                sender.yield_runtime()
            runtime.require_storage_maintenance(proof, self.home)
            with runtime.windows_storage_transfer(self.home) as receiver:
                sender.yield_runtime()
                with self.assertRaises(CoreStorageUnavailable):
                    runtime.require_storage_maintenance(proof, self.home)
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    runtime.personal_storage_runtime(self.home),
                ):
                    self.fail("handoff released admission before receiver acquisition")
                receiver.resume_runtime()
                receiver.require_runtime(self.home)
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    runtime.personal_storage_maintenance(self.home),
                ):
                    self.fail("runtime admitted maintenance")
                with runtime.personal_storage_runtime(self.home):
                    pass
                for operation in (
                    sender.yield_runtime,
                    sender.offer_runtime,
                    receiver.resume_runtime,
                ):
                    with self.assertRaises(CoreStorageUnavailable):
                        operation()
            with self.assertRaises(CoreStorageUnavailable):
                receiver.require_runtime(self.home)
        with runtime.personal_storage_maintenance(self.home):
            pass

    def test_failed_receiver_acquisition_never_replays_or_drops_admission(self):
        with runtime.personal_storage_runtime(self.home):
            pass
        with runtime.windows_storage_transfer(self.home) as sender:
            sender.claim()
            sender.offer_runtime()
            with runtime.windows_storage_transfer(self.home) as receiver:
                with self.assertRaises(CoreStorageUnavailable):
                    receiver.resume_runtime()
                sender.yield_runtime()
                with self.assertRaises(CoreStorageUnavailable):
                    receiver.resume_runtime()
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    runtime.personal_storage_maintenance(self.home),
                ):
                    self.fail("uncertain receiver released admission")


def native_child(home, operation):
    """Cooperative lock holder/probe, never Core or a selected database."""
    home = Path(home)
    if operation == "resume":
        with runtime.windows_storage_transfer(home) as receiver:
            print("reserved", flush=True)
            if input() != "resume":
                raise AssertionError("Unexpected runtime handoff instruction")
            receiver.resume_runtime()
            receiver.require_runtime(home)
            print("resumed", flush=True)
            if input() != "release":
                raise AssertionError("Unexpected runtime release instruction")
        print("released", flush=True)
        return
    enter = (
        runtime.personal_storage_maintenance
        if operation == "maintenance"
        else runtime.personal_storage_runtime
    )
    try:
        with enter(home, require_existing=True):
            print("held", flush=True)
            if operation == "hold" and input() != "release":
                raise AssertionError("Unexpected disposable child instruction")
        if operation == "hold":
            print("released", flush=True)
    except CoreStorageUnavailable:
        if operation == "hold":
            raise
        print("busy", flush=True)


@unittest.skipUnless(os.name == "nt", "native Windows process/file locks are required")
class WindowsStorageTransferNativeTests(unittest.TestCase):
    def setUp(self):
        from branespace.bootstrap.home.paths import ensure_home

        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.parent / "handoff")
        with runtime.personal_storage_runtime(self.home):
            pass

    def command(self, operation):
        source = str(Path(branespace.__file__).resolve().parent.parent)
        code = (
            "import sys;sys.path.insert(0,sys.argv[1]);"
            "from tests.unit.release.web_shell_delivery.windows_tasks.test_storage_transfer "
            "import native_child;native_child(sys.argv[2],sys.argv[3])"
        )
        return [sys.executable, "-I", "-B", "-c", code, source, str(self.home), operation]

    def probe(self, operation, expected):
        completed = subprocess.run(
            self.command(operation), capture_output=True, text=True, timeout=15
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), expected)

    @contextmanager
    def old_runtime(self):
        process = subprocess.Popen(
            self.command("hold"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        lines = queue.Queue()
        thread = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
        thread.start()
        try:
            self.assertEqual(lines.get(timeout=15).strip(), "held")
            yield process
        finally:
            if process.poll() is None:
                process.stdin.write("release\n")
                process.stdin.flush()
                try:
                    process.wait(15)
                except subprocess.TimeoutExpired:
                    # Only this inert disposable fixture process, no DB or Core.
                    process.kill()
                    process.wait(5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            thread.join(1)

    def release(self, process):
        output, error = process.communicate("release\n", timeout=15)
        self.assertEqual((process.returncode, output.strip(), error), (0, "released", ""))

    def test_real_process_handoff_has_no_runtime_or_maintenance_admission_gap(self):
        with self.old_runtime() as old:
            self.probe("runtime", "held")
            self.probe("maintenance", "busy")
            with runtime.windows_storage_transfer(self.home) as transfer:
                self.probe("runtime", "busy")
                self.probe("maintenance", "busy")
                self.release(old)
                self.probe("runtime", "busy")
                self.probe("maintenance", "busy")
                proof = transfer.claim()
                runtime.require_storage_maintenance(proof, self.home)
                self.probe("runtime", "busy")
                self.probe("maintenance", "busy")
            with self.assertRaises(CoreStorageUnavailable):
                runtime.require_storage_maintenance(proof, self.home)
        self.probe("runtime", "held")
        self.probe("maintenance", "held")
        self.assertFalse((self.home / "data/branespace.sqlite3").exists())

    def test_live_reader_refuses_claim_and_scope_retains_admission_until_cancellation(self):
        with self.old_runtime() as old:
            with runtime.windows_storage_transfer(self.home) as transfer:
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
                self.release(old)
                self.probe("runtime", "busy")
                with self.assertRaises(CoreStorageUnavailable):
                    transfer.claim()
            self.probe("runtime", "held")
            self.probe("maintenance", "held")

    def test_real_restart_handoff_keeps_maintenance_excluded_until_runtime_exit(self):
        with runtime.windows_storage_transfer(self.home) as sender:
            proof = sender.claim()
            sender.offer_runtime()
            self.probe("runtime", "busy")
            self.probe("maintenance", "busy")
            process = subprocess.Popen(
                self.command("resume"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                lines = queue.Queue()
                thread = threading.Thread(
                    target=lambda: lines.put(process.stdout.readline()), daemon=True
                )
                thread.start()
                self.assertEqual(lines.get(timeout=15).strip(), "reserved")
                thread.join(1)
                sender.yield_runtime()
                with self.assertRaises(CoreStorageUnavailable):
                    runtime.require_storage_maintenance(proof, self.home)
                self.probe("runtime", "busy")
                self.probe("maintenance", "busy")
                process.stdin.write("resume\n")
                process.stdin.flush()
                thread = threading.Thread(
                    target=lambda: lines.put(process.stdout.readline()), daemon=True
                )
                thread.start()
                self.assertEqual(lines.get(timeout=15).strip(), "resumed")
                thread.join(1)
                self.probe("runtime", "held")
                self.probe("maintenance", "busy")
                output, error = process.communicate("release\n", timeout=15)
                self.assertEqual((process.returncode, output.strip(), error), (0, "released", ""))
            finally:
                if process.poll() is None:
                    # Only the inert test lock holder, never a Core or database.
                    process.kill()
                    process.wait(5)
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
        self.probe("maintenance", "held")
        self.assertFalse((self.home / "data/branespace.sqlite3").exists())

    def test_missing_gate_is_not_created_and_foreign_home_proof_is_refused(self):
        from branespace.bootstrap.home.paths import ensure_home

        absent = ensure_home(self.parent / "missing")
        with self.assertRaises(CoreStorageUnavailable), runtime.windows_storage_transfer(absent):
            self.fail("transfer initialized a missing gate")
        self.assertFalse((absent / "config" / runtime.RUNTIME_ADMISSION_FILENAME).exists())
        with runtime.windows_storage_transfer(self.home) as transfer:
            proof = transfer.claim()
            with self.assertRaises(CoreStorageUnavailable):
                runtime.require_storage_maintenance(proof, absent)
            with runtime.personal_storage_runtime(absent):
                pass  # The reservation is per instance, never an account-wide lock.


def exercise_native_transfers():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WindowsStorageTransferNativeTests)
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
    if result.testsRun != 4 or result.skipped or not result.wasSuccessful():
        raise AssertionError("Native Windows storage transfer checks did not pass")


if __name__ == "__main__":
    unittest.main()
