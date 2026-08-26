from __future__ import annotations

import errno
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell_protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReady,
)
from branespace.app.runtime.web_shell_release_custody import MaterializedWebShell
from branespace.app.runtime.web_shell_supervisor import (
    WebShellCoreChildError,
    WebShellLaunchError,
    WebShellLaunchSpec,
    _adopt_bound_loopback_listener,
    _BoundedTail,
    _child,
    _listener_is_accepting,
    _parse_core_child_args,
    _require_supervision_pipe,
    _settle_child,
    _shutdown_children,
    start_web_shell,
)

SHELL_ORIGIN = "http://127.0.0.1:49152"
CORE_ORIGIN = "http://127.0.0.1:49153"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


class WebShellSupervisorTests(unittest.TestCase):
    def test_reserved_listener_is_bound_exact_loopback_and_core_adopts_it(self) -> None:
        adopted = Mock()
        adopted.family = socket.AF_INET
        adopted.type = socket.SOCK_STREAM
        adopted.getsockname.return_value = ("127.0.0.1", 49153)
        adopted.getsockopt.return_value = 0
        with patch(
            "branespace.app.runtime.web_shell_supervisor.socket.socket",
            return_value=adopted,
        ):
            observed = _adopt_bound_loopback_listener(8)
        self.assertIs(observed, adopted)
        adopted.set_inheritable.assert_called_once_with(False)

        unix_left, unix_right = socket.socketpair()
        descriptor = os.dup(unix_left.fileno())
        try:
            with self.assertRaisesRegex(WebShellCoreChildError, "not an exact bound loopback"):
                _adopt_bound_loopback_listener(descriptor)
        finally:
            unix_left.close()
            unix_right.close()

    def test_core_supervision_roles_require_noninheritable_pipes(self) -> None:
        read_descriptor, write_descriptor = os.pipe()
        try:
            os.set_inheritable(read_descriptor, True)
            _require_supervision_pipe(read_descriptor, label="Core parent-death")
            self.assertFalse(os.get_inheritable(read_descriptor))
            with (
                tempfile.TemporaryFile() as ordinary_file,
                self.assertRaisesRegex(WebShellCoreChildError, "supervision pipe"),
            ):
                _require_supervision_pipe(ordinary_file.fileno(), label="Core ready")
        finally:
            os.close(read_descriptor)
            os.close(write_descriptor)

    def test_core_listener_state_has_macos_socket_option_fallback(self) -> None:
        listener = Mock()
        listener.getsockopt.side_effect = OSError(errno.ENOPROTOOPT, "unsupported")
        listener.gettimeout.return_value = None
        listener.accept.side_effect = OSError(errno.EINVAL, "not listening")

        self.assertFalse(_listener_is_accepting(listener))

        listener.setblocking.assert_called_once_with(False)
        listener.settimeout.assert_called_once_with(None)

    def test_core_child_rejects_distinct_descriptors_that_alias_one_role(self) -> None:
        listener_read, listener_write = os.pipe()
        ready_read, ready_write = os.pipe()
        parent_alias = os.dup(ready_write)
        try:
            with self.assertRaisesRegex(WebShellCoreChildError, "alias"):
                _parse_core_child_args(
                    [
                        "--home",
                        "/private/tmp/brane-home",
                        "--listen-fd",
                        str(listener_read),
                        "--ready-fd",
                        str(ready_write),
                        "--parent-death-fd",
                        str(parent_alias),
                        "--shell-port",
                        "49152",
                    ]
                )
        finally:
            for descriptor in (
                listener_read,
                listener_write,
                ready_read,
                ready_write,
                parent_alias,
            ):
                os.close(descriptor)

    def test_started_session_has_explicit_idempotent_stop_and_redacted_repr(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            materialized = MaterializedWebShell(root=materialized_root)
            core = _sleeping_child("Core")
            shell = _sleeping_child("Shell")
            captured: list[TrustedWebShellLaunch] = []
            core_port = 49153
            shell_port = 49152
            listeners = [
                _FakeListener(core_port),
                _FakeListener(shell_port),
            ]
            with (
                patch(
                    "branespace.app.runtime.web_shell_supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._reserve_loopback_listener",
                    side_effect=listeners,
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._spawn_core",
                    return_value=(core, 1001),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.receive_core_ready_frame",
                    return_value=WebShellCoreReady(
                        core_origin=f"http://127.0.0.1:{core_port}",
                        trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell_supervisor._probe_shell"),
                patch("branespace.app.runtime.web_shell_supervisor.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.WEB_SHELL_SHUTDOWN_SECONDS",
                    0.1,
                ),
            ):
                session = start_web_shell(_spec(root), trusted_launch_sink=captured.append)
                self.assertEqual([item.url for item in captured], [TRUSTED_URL])
                self.assertNotIn(TRUSTED_URL, repr(session))
                session.stop()
                session.stop()

            self.assertIsNotNone(core.process.poll())
            self.assertIsNotNone(shell.process.poll())
            self.assertFalse(materialized_root.exists())
            self.assertNotIn(TRUSTED_URL, core.output.private_tail().decode(errors="replace"))
            self.assertNotIn(TRUSTED_URL, shell.errors.private_tail().decode(errors="replace"))

    def test_sink_failure_cleans_both_process_groups_without_redisclosure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            materialized = MaterializedWebShell(root=materialized_root)
            core = _sleeping_child("Core")
            shell = _sleeping_child("Shell")
            core_port = 49153
            shell_port = 49152
            listeners = [_FakeListener(core_port), _FakeListener(shell_port)]
            sink_calls = 0

            def fail_sink(_launch: TrustedWebShellLaunch) -> None:
                nonlocal sink_calls
                sink_calls += 1
                raise OSError("stdout unavailable")

            with (
                patch(
                    "branespace.app.runtime.web_shell_supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._reserve_loopback_listener",
                    side_effect=listeners,
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._spawn_core",
                    return_value=(core, 1001),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.receive_core_ready_frame",
                    return_value=WebShellCoreReady(
                        core_origin=f"http://127.0.0.1:{core_port}",
                        trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell_supervisor._probe_shell"),
                patch("branespace.app.runtime.web_shell_supervisor.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell_supervisor.WEB_SHELL_SHUTDOWN_SECONDS",
                    0.1,
                ),
                self.assertRaises(WebShellLaunchError) as raised,
            ):
                start_web_shell(_spec(root), trusted_launch_sink=fail_sink)

            self.assertEqual(sink_calls, 1)
            self.assertNotIn("stdout unavailable", str(raised.exception))
            self.assertNotIn(TRUSTED_URL, str(raised.exception))
            self.assertIsNotNone(core.process.poll())
            self.assertIsNotNone(shell.process.poll())

    def test_forced_cleanup_kills_and_reaps_term_ignoring_group(self) -> None:
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import signal,time; signal.signal(signal.SIGTERM, lambda *_: None); time.sleep(60)",
            ],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        read_descriptor, write_descriptor = os.pipe()
        os.close(read_descriptor)
        child = _child("Shell", process, write_descriptor)
        time.sleep(0.05)

        _settle_child(child, grace_seconds=0.05)
        os.close(write_descriptor)
        child.output.join()
        child.errors.join()

        self.assertIsNotNone(process.returncode)
        with self.assertRaises(ProcessLookupError):
            os.killpg(process.pid, 0)

    def test_cleanup_continues_to_core_after_shell_settle_failure(self) -> None:
        shell = Mock(role="Shell", parent_liveness_descriptor=101)
        shell.output = Mock()
        shell.errors = Mock()
        core = Mock(role="Core", parent_liveness_descriptor=102)
        core.output = Mock()
        core.errors = Mock()
        failure = WebShellLaunchError("Shell cleanup is incomplete.")
        with (
            patch("branespace.app.runtime.web_shell_supervisor._close_quietly") as close,
            patch(
                "branespace.app.runtime.web_shell_supervisor._settle_child",
                side_effect=(failure, None),
            ) as settle,
            self.assertRaisesRegex(WebShellLaunchError, "Shell cleanup"),
        ):
            _shutdown_children([core, shell])

        self.assertEqual([call.args[0] for call in close.call_args_list], [101, 102])
        self.assertEqual([call.args[0] for call in settle.call_args_list], [shell, core])
        shell.output.join.assert_called_once_with()
        core.errors.join.assert_called_once_with()

    def test_bounded_tail_retains_diagnostic_end_only(self) -> None:
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "print('a' * 10000 + 'TAIL')"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert process.stdout is not None
        tail = _BoundedTail(process.stdout, maximum_bytes=32)
        process.wait(timeout=2.0)
        tail.join()
        assert process.stderr is not None
        process.stderr.close()
        self.assertLessEqual(len(tail.private_tail()), 32)
        self.assertTrue(tail.private_tail().rstrip().endswith(b"TAIL"))


def _sleeping_child(role: str):
    process = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import time; time.sleep(60)"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    read_descriptor, write_descriptor = os.pipe()
    os.close(read_descriptor)
    return _child(role, process, write_descriptor)


def _spec(root: Path) -> WebShellLaunchSpec:
    path = root / "fixture"
    path.write_bytes(b"fixture")
    return WebShellLaunchSpec(
        compatibility_record_path=path,
        expected_compatibility_record_sha256="sha256:" + "1" * 64,
        compatibility_lock_path=path,
        shell_archive_path=path,
        core_wheel_path=path,
        integration_contract_path=path,
        app_home=root / "home",
    )


class _FakeListener:
    def __init__(self, port: int) -> None:
        self.port = port
        self.closed = False

    def getsockname(self) -> tuple[str, int]:
        return ("127.0.0.1", self.port)

    def close(self) -> None:
        self.closed = True


if __name__ == "__main__":
    unittest.main()
