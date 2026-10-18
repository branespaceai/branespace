"""A live child keeps the supervisor's private runtime custody during cleanup."""

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import _Child
from branespace.app.runtime.web_shell.supervisor import (
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
    WebShellSession,
)
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@unittest.skipUnless(os.name == "posix", "Disposable POSIX child and runtime lock")
class SupervisorSettlementCustodyTests(unittest.TestCase):
    @contextmanager
    def running(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            runtime_parent = Path(directory) / "materialized"
            runtime_parent.mkdir()
            custody = _acquire_installed_runtime_lock(home)
            storage_custody = ExitStack()
            storage_custody.enter_context(personal_storage_runtime(home))
            read_fd, write_fd = os.pipe()
            process = subprocess.Popen(
                [sys.executable, "-B", "-c", "import sys; sys.stdin.buffer.read()"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            child = _Child("Core", process, write_fd, Mock(), Mock())
            owner = object.__new__(WebShellSession)
            owner._closed = False
            owner._shutdown_requested = threading.Event()
            owner._lifecycle_lock, owner._lock = threading.Lock(), threading.Lock()
            owner._children = [child]
            owner._materialized = Mock()
            owner._runtime_parent = runtime_parent
            owner._core_listener, owner._shell_listener = Mock(), Mock()
            owner._runtime_lock = Mock(wraps=custody)
            owner._control_listener, owner._control_thread = Mock(), Mock()
            owner._storage_runtime_gate = MagicMock()
            owner._storage_runtime_gate.__exit__.side_effect = storage_custody.__exit__
            try:
                yield owner, child, home
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=2)
                process.stdin.close()
                custody.close()
                storage_custody.close()
                for descriptor in (read_fd, child.parent_liveness_descriptor):
                    with suppress(OSError):
                        os.close(descriptor)

    def assert_custody_retained(self, owner, child, home):
        self.assertIsNone(child.process.poll())
        with self.assertRaises(WebShellRuntimeAlreadyActiveError):
            extra = _acquire_installed_runtime_lock(home)
            extra.close()
        with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
            pass
        self.assertFalse(owner._closed)
        self.assertEqual(owner._children, [child])
        owner._runtime_lock.close.assert_not_called()
        owner._storage_runtime_gate.__exit__.assert_not_called()
        owner._materialized.close.assert_not_called()

    def test_failed_child_settlement_retains_custody_until_retry_observes_exit(self):
        with self.running() as (owner, child, home):
            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor._shutdown_children",
                    side_effect=WebShellLaunchError("child still active"),
                ),
                self.assertRaises(WebShellLaunchError),
            ):
                owner.stop()
            self.assert_custody_retained(owner, child, home)
            child.process.stdin.close()
            child.process.wait(timeout=2)
            owner.stop()
            owner._runtime_lock.close.assert_called_once()
            owner._storage_runtime_gate.__exit__.assert_called_once()
            self.assertTrue(owner._closed)
            with _acquire_installed_runtime_lock(home), personal_storage_maintenance(home):
                pass
            owner.stop()
            owner._runtime_lock.close.assert_called_once()

    def test_cleanup_return_without_child_exit_cannot_release_custody(self):
        with self.running() as (owner, child, home):
            with (
                patch("branespace.app.runtime.web_shell.supervisor._shutdown_children"),
                self.assertRaises(WebShellLaunchError),
            ):
                owner.stop()
            self.assert_custody_retained(owner, child, home)

    def test_retry_does_not_close_a_reused_descriptor_or_join_live_output(self):
        from branespace.app.runtime.web_shell.supervisor import _shutdown_children

        with self.running() as (owner, child, home):
            original = child.parent_liveness_descriptor
            channel = Mock()
            child.control = channel
            with patch(
                "branespace.app.runtime.web_shell.supervisor._settle_child",
                side_effect=WebShellLaunchError("still active"),
            ):
                with self.assertRaises(WebShellLaunchError):
                    _shutdown_children([child])
                replacement = os.open(os.devnull, os.O_RDONLY)
                try:
                    if replacement != original:
                        os.dup2(replacement, original)
                    with self.assertRaises(WebShellLaunchError):
                        _shutdown_children([child])
                    os.fstat(original)
                    self.assertEqual(child.parent_liveness_descriptor, -1)
                    self.assertIsNone(child.control)
                    channel.close.assert_called_once()
                    child.output.join.assert_not_called()
                    child.errors.join.assert_not_called()
                    self.assert_custody_retained(owner, child, home)
                finally:
                    os.close(original)
                    if replacement != original:
                        os.close(replacement)

    def test_shared_shutdown_helper_also_requires_actual_exit(self):
        from branespace.app.runtime.web_shell.supervisor import _shutdown_children

        with (
            self.running() as (_owner, child, _home),
            patch("branespace.app.runtime.web_shell.supervisor._settle_child"),
            self.assertRaises(WebShellLaunchError),
        ):
            _shutdown_children([child])
