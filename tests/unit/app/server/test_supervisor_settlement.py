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
    def test_failed_control_start_cleans_staged_native_holder(self):
        from uuid import uuid4

        staged = Mock()
        with (
            patch(
                "branespace.app.runtime.web_shell.supervisor.prepare_update_handoff",
                return_value=staged,
            ),
            patch("threading.Thread.start", side_effect=RuntimeError("fixture start failure")),
            self.assertRaisesRegex(RuntimeError, "fixture start failure"),
        ):
            WebShellSession(
                children=[],
                materialized=Mock(),
                runtime_parent=Path("/fixture"),
                core_listener=Mock(),
                shell_listener=Mock(),
                runtime_lock=Mock(),
                control_listener=Mock(),
                shell_origin="http://127.0.0.1:9000",
                spec=Mock(),
                release=Mock(),
                installation_id=str(uuid4()),
                supervisor_lifetime_id=str(uuid4()),
                storage_runtime_gate=Mock(),
            )
        staged.close.assert_called_once_with()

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
            owner._native_handoff = None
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
                "branespace.app.runtime.web_shell.processes._settle_child",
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
            patch("branespace.app.runtime.web_shell.processes._settle_child"),
            self.assertRaises(WebShellLaunchError),
        ):
            _shutdown_children([child])


@unittest.skipUnless(os.name == "posix", "Disposable native child handles")
class PreparedUpdateShutdownTests(unittest.TestCase):
    @contextmanager
    def children(self, core_code=77, shell_code=0):
        children = []
        try:
            for role, code in (("Core", core_code), ("Shell", shell_code)):
                read_fd, write_fd = os.pipe()
                try:
                    process = subprocess.Popen(
                        [
                            sys.executable,
                            "-B",
                            "-c",
                            "import sys; sys.stdin.buffer.read(); sys.exit(int(sys.argv[1]))",
                            str(code),
                        ],
                        stdin=read_fd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                finally:
                    os.close(read_fd)
                children.append(_Child(role, process, write_fd, Mock(), Mock()))
            yield children
        finally:
            for child in children:
                if child.process.poll() is None:
                    child.process.kill()
                child.process.wait(timeout=2)
                with suppress(OSError):
                    os.close(child.parent_liveness_descriptor)

    def test_lost_ack_is_reconciled_only_by_exact_native_exit_and_shell_settlement(self):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.runtime.web_shell.control import WebShellUpdateRequest
        from branespace.app.runtime.web_shell.processes import PreparedUpdateShutdown

        request = WebShellUpdateRequest(
            str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64
        )
        with self.children() as children:
            update = PreparedUpdateShutdown(request, children)
            self.assertEqual(update.result().state, "unavailable")
            core, shell = children
            os.close(core.parent_liveness_descriptor)
            core.parent_liveness_descriptor = -1
            core.process.wait(timeout=2)
            wrong = update.result(replace(request, selection_digest="b" * 64))
            self.assertEqual(wrong.state, "unavailable")
            os.fstat(shell.parent_liveness_descriptor)
            self.assertIn(update.result().state, {"stopping", "stopped"})
            shell.process.wait(timeout=2)
            self.assertEqual(update.result().state, "stopped")
            self.assertEqual(update.result().state, "stopped")
            self.assertEqual(
                update.result(replace(request, operation="cancel_update")).state, "unavailable"
            )

    def test_crash_ordinary_exit_or_shell_failure_never_proves_update_settlement(self):
        from uuid import uuid4

        from branespace.app.runtime.web_shell.control import WebShellUpdateRequest
        from branespace.app.runtime.web_shell.processes import PreparedUpdateShutdown

        for core_code, shell_code in ((0, 0), (1, 0), (75, 0), (76, 0), (77, 1)):
            with (
                self.subTest(core=core_code, shell=shell_code),
                self.children(core_code, shell_code) as children,
            ):
                request = WebShellUpdateRequest(
                    str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64
                )
                update = PreparedUpdateShutdown(request, children)
                core, shell = children
                os.close(core.parent_liveness_descriptor)
                core.parent_liveness_descriptor = -1
                core.process.wait(timeout=2)
                result = update.result()
                if core_code == 77:
                    shell.process.wait(timeout=2)
                    result = update.result()
                else:
                    os.fstat(shell.parent_liveness_descriptor)
                self.assertEqual(result.state, "unavailable")

    def session(self, children):
        session = object.__new__(WebShellSession)
        session._native_handoff = None
        session._children = children
        session._lifecycle_lock, session._lock = threading.Lock(), threading.Lock()
        session._closed = False
        session._shutdown_requested = threading.Event()
        session._update_shutdown = None
        return session

    def test_stop_and_automatic_restart_are_serialized_against_the_same_children(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from uuid import uuid4

        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateRequest,
            WebShellUpdateResult,
        )

        request = WebShellUpdateRequest(
            str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64
        )
        entered, release = threading.Event(), threading.Event()

        def exchange(_session, command):
            state = "ready"
            if command.operation == "stop_update":
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("Disposable stop was not released")
                state = "stopping"
            return WebShellUpdateResult.for_request(
                command, generation_id=request.generation_id, state=state
            )

        with self.children() as children, ThreadPoolExecutor(max_workers=2) as pool:
            session = self.session(children)
            with patch.object(WebShellSession, "_exchange_core_control", exchange):
                pending = pool.submit(session._handle_control, request)
                try:
                    self.assertTrue(entered.wait(1))
                    restart = pool.submit(session._restart_children)
                    with self.assertRaises(TimeoutError):
                        restart.result(timeout=0.02)
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=2).state, "stopping")
                self.assertFalse(restart.result(timeout=2))
            self.assertIsNotNone(session._update_shutdown)
            self.assertEqual(session._children, children)
            self.assertTrue(all(child.process.poll() is None for child in children))

    def test_only_fresh_exact_ready_after_stop_refusal_releases_supervisor_attempt(self):
        from uuid import uuid4

        from branespace.app.runtime.web_shell.control import (
            WebShellControlError,
            WebShellUpdateRequest,
            WebShellUpdateResult,
        )

        request = WebShellUpdateRequest(
            str(uuid4()), "stop_update", str(uuid4()), str(uuid4()), "a" * 64
        )
        for definite in (True, False):
            with self.subTest(definite=definite), self.children() as children:
                session = self.session(children)
                operations = []

                def exchange(_session, command, *, operations=operations, definite=definite):
                    operations.append(command.operation)
                    state = "ready"
                    if command.operation == "stop_update":
                        state = "unavailable"
                        if not definite:
                            raise WebShellControlError("Lost response")
                    return WebShellUpdateResult.for_request(
                        command, generation_id=request.generation_id, state=state
                    )

                with patch.object(WebShellSession, "_exchange_core_control", exchange):
                    self.assertEqual(session._handle_control(request).state, "unavailable")
                    if definite:
                        self.assertIsNone(session._update_shutdown)
                        self.assertEqual(
                            operations, ["inspect_update", "stop_update", "inspect_update"]
                        )
                    else:
                        self.assertIsNotNone(session._update_shutdown)
                        self.assertEqual(session._handle_control(request).state, "unavailable")
                        self.assertEqual(operations, ["inspect_update", "stop_update"])
                self.assertTrue(all(child.process.poll() is None for child in children))
