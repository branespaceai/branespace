from __future__ import annotations

import errno
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID

from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,
    WebShellCoreControlRequest,
    WebShellCoreControlResult,
    receive_control_payload,
    send_control_payload,
)
from branespace.app.runtime.web_shell.core_child import (
    _CORE_OPERATOR_RESTART_EXIT_CODE,
    _CORE_RUNTIME_ROLLOVER_EXIT_CODE,
    WebShellCoreChildError,
    _adopt_bound_loopback_listener,
    _adopt_core_control_socket,
    _core_child_main,
    _listener_is_accepting,
    _parse_core_child_args,
    _require_supervision_pipe,
    _start_core_control_server,
)
from branespace.app.runtime.web_shell.installed_endpoints import (
    _reserve_different_loopback_listener,
    _reserve_loopback_listener,
)
from branespace.app.runtime.web_shell.processes import (
    _BoundedTail,
    _child,
    _settle_child,
)
from branespace.app.runtime.web_shell.protocol import (
    TrustedWebShellLaunch,
    WebShellCoreReadyV2,
)
from branespace.app.runtime.web_shell.release_custody import MaterializedWebShell
from branespace.app.runtime.web_shell.supervisor import (
    WEB_SHELL_CHILD_RESTART_LIMIT,
    WebShellLaunchError,
    WebShellSession,
    _shutdown_children,
    start_web_shell,
)
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home
from tests.unit.app.runtime.web_shell_supervisor_fixtures import (
    _FakeControlListener,
    _FakeListener,
    _sleeping_child,
    _spec,
)

SHELL_ORIGIN = "http://127.0.0.1:49152"
CORE_ORIGIN = "http://127.0.0.1:49153"
SUPERVISOR_LIFETIME_ID = "10000000-0000-4000-8000-000000000009"
TRUSTED_URL = (
    f"{SHELL_ORIGIN}/#branespace_handoff={'a' * 43}&branespace_presenter_handoff={'b' * 43}"
)


class WebShellSupervisorTests(unittest.TestCase):
    def test_stable_listener_reclaims_closed_connections_but_refuses_live_owner(self) -> None:
        listener = self.enterContext(_reserve_different_loopback_listener(1))
        self.assertNotEqual(listener.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)
        if hasattr(socket, "SO_REUSEPORT"):
            self.assertEqual(listener.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT), 0)
        listener.listen(1)
        port = listener.getsockname()[1]
        with self.assertRaises(OSError):
            _reserve_loopback_listener(port, reuse_address=True)
        client = self.enterContext(socket.create_connection(("127.0.0.1", port), timeout=2))
        accepted, _ = listener.accept()
        # The server actively closes: its accepted connection enters TIME_WAIT.
        accepted.shutdown(socket.SHUT_WR)
        accepted.close()
        self.assertEqual(client.recv(1), b"")
        client.close()
        listener.close()
        with _reserve_loopback_listener(port, reuse_address=True) as replacement:
            self.assertEqual(replacement.getsockname(), ("127.0.0.1", port))
            replacement.listen(1)
            with self.assertRaises(OSError):
                _reserve_loopback_listener(port, reuse_address=True)

    def test_supervised_core_returns_private_rollover_exit_code_after_request(self) -> None:
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        args = SimpleNamespace(
            home=ensure_home(Path(temporary).resolve() / "home"),
            listen_fd=10,
            ready_fd=11,
            parent_death_fd=12,
            shell_port=49152,
            installation_id="10000000-0000-4000-8000-000000000001",
            supervisor_lifetime_id=SUPERVISOR_LIFETIME_ID,
            control_fd=13,
            record_preparation_fd=None,
            issue_initial_pairing=False,
            development_foundation=False,
            listener_already_active=False,
            plugin_source_root=[],
        )
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        control = Mock()
        control_thread = Mock()
        app = SimpleNamespace(
            state=SimpleNamespace(begin_request_drain=Mock(), update_preparation=Mock())
        )
        request_runtime_rollover = None

        def create_app(**kwargs):
            nonlocal request_runtime_rollover
            self.assertEqual(
                kwargs["supervisor_lifetime_id"],
                SUPERVISOR_LIFETIME_ID,
            )
            request_runtime_rollover = kwargs["request_runtime_rollover"]
            return app

        def serve_core(**kwargs):
            assert request_runtime_rollover is not None
            self.assertIs(kwargs["begin_request_drain"], app.state.begin_request_drain)
            self.assertFalse(kwargs["runtime_rollover_requested"]())
            self.assertTrue(request_runtime_rollover())
            self.assertTrue(kwargs["runtime_rollover_requested"]())
            return True

        with (
            patch(
                "branespace.app.runtime.web_shell.core_child._parse_core_child_args",
                return_value=args,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._adopt_bound_loopback_listener",
                return_value=listener,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._adopt_core_control_socket",
                return_value=control,
            ),
            patch("branespace.app.runtime.web_shell.core_child._require_supervision_pipe"),
            patch("branespace.app.runtime.web_shell.core_child.start_parent_death_watcher"),
            patch(
                "branespace.app.server.application.main.create_server_app",
                side_effect=create_app,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._start_core_control_server",
                return_value=control_thread,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._serve_core_child",
                side_effect=serve_core,
            ),
        ):
            result = _core_child_main([])

        self.assertEqual(result, _CORE_RUNTIME_ROLLOVER_EXIT_CODE)
        listener.close.assert_called_once_with()
        control.close.assert_called_once_with()
        control_thread.join.assert_called_once_with(timeout=1.0)

    def test_supervised_core_does_not_classify_armed_external_shutdown_as_rollover(
        self,
    ) -> None:
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        args = SimpleNamespace(
            home=ensure_home(Path(temporary).resolve() / "home"),
            listen_fd=10,
            ready_fd=11,
            parent_death_fd=12,
            shell_port=49152,
            installation_id="10000000-0000-4000-8000-000000000001",
            supervisor_lifetime_id=SUPERVISOR_LIFETIME_ID,
            control_fd=13,
            record_preparation_fd=None,
            issue_initial_pairing=False,
            development_foundation=False,
            listener_already_active=False,
            plugin_source_root=[],
        )
        listener = Mock()
        listener.getsockname.return_value = ("127.0.0.1", 49153)
        control = Mock()
        control_thread = Mock()
        app = SimpleNamespace(
            state=SimpleNamespace(begin_request_drain=Mock(), update_preparation=Mock())
        )
        request_runtime_rollover = None

        def create_app(**kwargs):
            nonlocal request_runtime_rollover
            request_runtime_rollover = kwargs["request_runtime_rollover"]
            return app

        def serve_core(**_kwargs):
            assert request_runtime_rollover is not None
            self.assertTrue(request_runtime_rollover())
            return False

        with (
            patch(
                "branespace.app.runtime.web_shell.core_child._parse_core_child_args",
                return_value=args,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._adopt_bound_loopback_listener",
                return_value=listener,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._adopt_core_control_socket",
                return_value=control,
            ),
            patch("branespace.app.runtime.web_shell.core_child._require_supervision_pipe"),
            patch("branespace.app.runtime.web_shell.core_child.start_parent_death_watcher"),
            patch(
                "branespace.app.server.application.main.create_server_app",
                side_effect=create_app,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._start_core_control_server",
                return_value=control_thread,
            ),
            patch(
                "branespace.app.runtime.web_shell.core_child._serve_core_child",
                side_effect=serve_core,
            ),
        ):
            result = _core_child_main([])

        self.assertEqual(result, 0)
        listener.close.assert_called_once_with()
        control.close.assert_called_once_with()
        control_thread.join.assert_called_once_with(timeout=1.0)

    def test_core_control_issues_only_on_explicit_pair_request(self) -> None:
        left, right = socket.socketpair()
        issued = SimpleNamespace(
            url=TRUSTED_URL,
            launch_id="10000000-0000-4000-8000-000000000002",
            expires_at="2026-09-05T12:05:00.000000Z",
        )
        issuer = Mock()
        issuer.issue_launch.return_value = issued
        app = SimpleNamespace(state=SimpleNamespace(trusted_shell_launch_issuer=issuer))
        thread = _start_core_control_server(left, app=app)
        request = WebShellCoreControlRequest(
            request_id="10000000-0000-4000-8000-000000000001",
            operation="pair",
        )
        try:
            send_control_payload(right, request.to_payload())
            result = WebShellCoreControlResult.from_payload(receive_control_payload(right))
        finally:
            right.close()
            left.close()
            thread.join(timeout=1)

        issuer.issue_launch.assert_called_once_with()
        self.assertEqual(result.trusted_launch.url, TRUSTED_URL)
        self.assertNotIn(TRUSTED_URL, repr(result))

    def test_reserved_listener_is_bound_exact_loopback_and_core_adopts_it(self) -> None:
        adopted = Mock()
        adopted.family = socket.AF_INET
        adopted.type = socket.SOCK_STREAM
        adopted.getsockname.return_value = ("127.0.0.1", 49153)
        adopted.getsockopt.return_value = 0
        with patch(
            "branespace.app.runtime.web_shell.supervisor.socket.socket",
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

        left, right = socket.socketpair()
        descriptor = os.dup(left.fileno())
        try:
            adopted = _adopt_core_control_socket(descriptor)
            self.assertEqual(adopted.family, socket.AF_UNIX)
            self.assertFalse(adopted.get_inheritable())
            adopted.close()
        finally:
            left.close()
            right.close()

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
        control_left, control_right = socket.socketpair()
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
                        "--installation-id",
                        "10000000-0000-4000-8000-000000000001",
                        "--supervisor-lifetime-id",
                        SUPERVISOR_LIFETIME_ID,
                        "--control-fd",
                        str(control_left.fileno()),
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
            control_left.close()
            control_right.close()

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
                _FakeListener(shell_port),
                _FakeListener(core_port),
            ]
            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor.bind_installed_runtime_control",
                    return_value=_FakeControlListener(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_loopback_listener",
                    side_effect=listeners,
                ) as reserve,
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_core",
                    return_value=(core, 1001),
                ) as spawn_core,
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                    return_value=WebShellCoreReadyV2(
                        core_origin=f"http://127.0.0.1:{core_port}",
                        initial_trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell.supervisor._probe_shell"),
                patch("branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
                    0.1,
                ),
            ):
                open_origin = Mock()
                session = start_web_shell(
                    _spec(root), trusted_launch_sink=captured.append, paired_origin_sink=open_origin
                )
                open_origin.assert_not_called()
                self.assertEqual(reserve.call_args_list[0].kwargs, {"reuse_address": True})
                self.assertEqual([item.url for item in captured], [TRUSTED_URL])
                self.assertNotIn(TRUSTED_URL, repr(session))
                supervisor_lifetime_id = spawn_core.call_args.kwargs["supervisor_lifetime_id"]
                self.assertEqual(UUID(supervisor_lifetime_id).version, 4)
                self.assertEqual(
                    session._supervisor_lifetime_id,
                    supervisor_lifetime_id,
                )
                session.stop()
                session.stop()

            self.assertIsNotNone(core.process.poll())
            self.assertIsNotNone(shell.process.poll())
            self.assertFalse(materialized_root.exists())
            self.assertNotIn(TRUSTED_URL, core.output.private_tail().decode(errors="replace"))
            self.assertNotIn(TRUSTED_URL, shell.errors.private_tail().decode(errors="replace"))
            self.assertTrue(load_installed_runtime_metadata(root / "home").initial_pairing_issued)

    def test_restart_with_completed_cutover_does_not_mint_or_disclose(self) -> None:
        trusted = Mock()
        with (
            self._paired_restart() as (spec, _),
            start_web_shell(spec, trusted_launch_sink=trusted),
        ):
            pass
        trusted.assert_not_called()

    def test_foreground_open_navigates_once_to_ready_paired_origin(self) -> None:
        trusted = Mock()
        with self._paired_restart() as (spec, probe):
            opener = Mock(side_effect=lambda origin: probe.assert_called_once_with(49152))
            with start_web_shell(spec, trusted_launch_sink=trusted, paired_origin_sink=opener):
                pass
        opener.assert_called_once_with(SHELL_ORIGIN)
        trusted.assert_not_called()

    def test_paired_browser_open_failure_settles_without_a_new_grant(self) -> None:
        trusted = Mock()
        opener = Mock(side_effect=OSError("private browser diagnostic"))
        with (
            self._paired_restart() as (spec, _),
            self.assertRaisesRegex(WebShellLaunchError, "Web Shell browser open failed"),
        ):
            start_web_shell(spec, trusted_launch_sink=trusted, paired_origin_sink=opener)
        opener.assert_called_once_with(SHELL_ORIGIN)
        trusted.assert_not_called()

    @contextmanager
    def _paired_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            app_home = ensure_home(root / "home")
            metadata = InstalledRuntimeMetadata.create(
                shell_port=49152
            ).mark_initial_pairing_issued()
            persist_installed_runtime_metadata(app_home, metadata)
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            materialized = MaterializedWebShell(root=materialized_root)
            core = _sleeping_child("Core")
            shell = _sleeping_child("Shell")
            self.addCleanup(_shutdown_children, [core, shell])
            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor.bind_installed_runtime_control",
                    return_value=_FakeControlListener(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_loopback_listener",
                    side_effect=[_FakeListener(49152), _FakeListener(49153)],
                ) as reserve,
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_core",
                    return_value=(core, 1001),
                ) as spawn_core,
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                    return_value=WebShellCoreReadyV2(
                        core_origin="http://127.0.0.1:49153",
                        initial_trusted_launch=None,
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell.supervisor._probe_shell") as probe,
                patch("branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
                    0.1,
                ),
            ):
                yield _spec(root), probe
                self.assertEqual(reserve.call_args_list[0].args, (49152,))
                self.assertEqual(reserve.call_args_list[0].kwargs, {"reuse_address": True})
            self.assertFalse(spawn_core.call_args.kwargs["issue_initial_pairing"])
            self.assertEqual(load_installed_runtime_metadata(app_home), metadata)
            self.assertIsNotNone(core.process.poll())
            self.assertIsNotNone(shell.process.poll())

    def test_confirmed_origin_rebind_revokes_old_bindings_and_pairs_new_origin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            app_home = ensure_home(root / "home")
            metadata = InstalledRuntimeMetadata.create(
                shell_port=49152
            ).mark_initial_pairing_issued()
            persist_installed_runtime_metadata(app_home, metadata)
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            materialized = MaterializedWebShell(root=materialized_root)
            core = _sleeping_child("Core")
            shell = _sleeping_child("Shell")
            rebound_origin = "http://127.0.0.1:49154"
            rebound_url = TRUSTED_URL.replace(SHELL_ORIGIN, rebound_origin)
            sink = Mock()
            binding_store = Mock()
            storage_owner = MagicMock()
            storage_owner.__enter__.return_value = storage_owner
            storage_owner.browser_binding_storage.return_value = binding_store

            def observe_rebind_marker(*, installation_id: str, storage_provider) -> int:
                armed = load_installed_runtime_metadata(app_home)
                self.assertEqual(installation_id, metadata.installation_id)
                self.assertIs(storage_provider, binding_store)
                self.assertFalse(armed.initial_pairing_issued)
                return 1

            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor.select_core_storage",
                    return_value=storage_owner,
                ) as selection,
                patch(
                    "branespace.app.runtime.web_shell.supervisor.bind_installed_runtime_control",
                    return_value=_FakeControlListener(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.revoke_browser_bindings_for_origin_rebind",
                    side_effect=observe_rebind_marker,
                ) as revoke_bindings,
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_different_loopback_listener",
                    return_value=_FakeListener(49154),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_loopback_listener",
                    return_value=_FakeListener(49153),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_core",
                    return_value=(core, 1001),
                ) as spawn_core,
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                    return_value=WebShellCoreReadyV2(
                        core_origin=CORE_ORIGIN,
                        initial_trusted_launch=TrustedWebShellLaunch(rebound_url),
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell.supervisor._probe_shell"),
                patch("branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
                    0.1,
                ),
            ):
                session = start_web_shell(
                    replace(_spec(root), rebind_origin=True),
                    trusted_launch_sink=sink,
                )
                session.stop()

            revoke_bindings.assert_called_once_with(
                installation_id=metadata.installation_id,
                storage_provider=binding_store,
            )
            selection.assert_called_once_with(app_home)
            self.assertTrue(spawn_core.call_args.kwargs["issue_initial_pairing"])
            self.assertEqual(spawn_core.call_args.kwargs["shell_port"], 49154)
            sink.assert_called_once()
            self.assertEqual(sink.call_args.args[0].url, rebound_url)
            persisted = load_installed_runtime_metadata(app_home)
            self.assertEqual(persisted.installation_id, metadata.installation_id)
            self.assertEqual(persisted.shell_port, 49154)
            self.assertTrue(persisted.initial_pairing_issued)

    def test_origin_rebind_storage_failure_preserves_origin_and_pairing_marker(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            app_home = ensure_home(root / "home")
            metadata = InstalledRuntimeMetadata.create(
                shell_port=49152
            ).mark_initial_pairing_issued()
            persist_installed_runtime_metadata(app_home, metadata)
            materialized_root = root / "materialized"
            materialized_root.mkdir()
            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor.bind_installed_runtime_control",
                    return_value=_FakeControlListener(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.materialize_verified_web_shell",
                    return_value=MaterializedWebShell(root=materialized_root),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_different_loopback_listener"
                ) as reserve,
                patch("branespace.app.runtime.web_shell.supervisor._spawn_core") as spawn,
                self.assertRaises(WebShellLaunchError),
            ):
                # This is the actual selector's missing-Core failure, before the
                # supervisor arms a new pairing or replaces the stable origin.
                start_web_shell(
                    replace(_spec(root), rebind_origin=True), trusted_launch_sink=Mock()
                )
            self.assertEqual(load_installed_runtime_metadata(app_home), metadata)
            reserve.assert_not_called()
            spawn.assert_not_called()

    def test_running_origin_rebind_arms_recovery_before_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            spec = _spec(root)
            metadata = InstalledRuntimeMetadata.create(
                shell_port=49152
            ).mark_initial_pairing_issued()
            persist_installed_runtime_metadata(spec.app_home, metadata)
            session = object.__new__(WebShellSession)
            session._update_shutdown = None
            session._spec = spec
            session._installation_id = metadata.installation_id
            session._shell_origin = metadata.shell_origin
            session._shutdown_requested = threading.Event()
            request = WebShellControlRequest(
                request_id="10000000-0000-4000-8000-000000000001",
                operation="origin_rebind",
                confirm_origin_rebind=True,
            )
            with patch.object(
                WebShellSession,
                "_exchange_core_control",
                return_value=WebShellCoreControlResult(
                    request_id=request.request_id,
                    operation="revoke_origin",
                    state="ok",
                    revoked_binding_count=1,
                ),
            ):
                result = session._handle_control(request)

            self.assertEqual(result.state, "ok")
            self.assertTrue(session._shutdown_requested.is_set())
            armed = load_installed_runtime_metadata(spec.app_home)
            self.assertFalse(armed.initial_pairing_issued)

    def test_only_private_core_rollover_exit_uses_free_first_restart_attempt(self) -> None:
        cases = (
            ("Core", _CORE_RUNTIME_ROLLOVER_EXIT_CODE, True),
            ("Core", _CORE_OPERATOR_RESTART_EXIT_CODE, True),
            ("Shell", _CORE_OPERATOR_RESTART_EXIT_CODE, False),
            ("Core", 1, False),
            ("Shell", _CORE_RUNTIME_ROLLOVER_EXIT_CODE, False),
        )
        for role, status, expected_exemption in cases:
            with self.subTest(role=role, status=status):
                session = object.__new__(WebShellSession)
                session._update_shutdown = None
                session._shutdown_requested = threading.Event()
                session._lock = threading.Lock()
                session._closed = False
                session._supervisor_lifetime_id = "old-lifetime"
                child = Mock(role=role)
                child.process.poll.return_value = status
                session._children = [child]
                observed: list[dict[str, object]] = []

                def restart(
                    _session=session,
                    _observed=observed,
                    **kwargs,
                ) -> bool:
                    _observed.append(kwargs)
                    _session._shutdown_requested.set()
                    return True

                with patch.object(
                    WebShellSession,
                    "_restart_children_until_ready",
                    side_effect=restart,
                ):
                    self.assertEqual(session.wait(), 0)

                self.assertEqual(
                    session._supervisor_lifetime_id != "old-lifetime",
                    role == "Core" and status == _CORE_OPERATOR_RESTART_EXIT_CODE,
                )
                self.assertEqual(
                    observed,
                    ([{"exempt_first_attempt_from_budget": True}] if expected_exemption else [{}]),
                )

    def test_failed_planned_restart_uses_ordinary_budget_after_free_attempt(self) -> None:
        session = object.__new__(WebShellSession)
        session._update_shutdown = None
        session._shutdown_requested = threading.Event()
        session._lock = threading.Lock()
        session._closed = False
        session._restart_history = deque()
        attempts: list[bool] = []

        def fail_until_third(*, consume_restart_budget: bool = True) -> bool:
            attempts.append(consume_restart_budget)
            if consume_restart_budget:
                session._restart_history.append(time.monotonic())
            return len(attempts) == 3

        with patch.object(
            WebShellSession,
            "_restart_children",
            side_effect=fail_until_third,
        ):
            self.assertTrue(
                session._restart_children_until_ready(
                    exempt_first_attempt_from_budget=True,
                )
            )

        self.assertEqual(attempts, [False, True, True])
        self.assertEqual(len(session._restart_history), 2)

    def test_failed_planned_restart_stops_after_free_attempt_and_full_crash_budget(
        self,
    ) -> None:
        session = object.__new__(WebShellSession)
        session._update_shutdown = None
        session._shutdown_requested = threading.Event()
        session._lock = threading.Lock()
        session._closed = False
        session._restart_history = deque()
        attempts: list[bool] = []

        def fail(*, consume_restart_budget: bool = True) -> bool:
            attempts.append(consume_restart_budget)
            if consume_restart_budget:
                session._restart_history.append(time.monotonic())
            return False

        with patch.object(
            WebShellSession,
            "_restart_children",
            side_effect=fail,
        ):
            self.assertFalse(
                session._restart_children_until_ready(
                    exempt_first_attempt_from_budget=True,
                )
            )

        self.assertEqual(attempts, [False, True, True, True])
        self.assertEqual(
            len(session._restart_history),
            WEB_SHELL_CHILD_RESTART_LIMIT,
        )

    def test_failed_child_replacements_use_the_full_bounded_retry_budget(self) -> None:
        session = object.__new__(WebShellSession)
        session._update_shutdown = None
        session._shutdown_requested = threading.Event()
        session._lock = threading.Lock()
        session._closed = False
        session._restart_history = deque()
        attempts = 0

        def fail_twice_then_recover(*, consume_restart_budget: bool = True) -> bool:
            nonlocal attempts
            self.assertTrue(consume_restart_budget)
            attempts += 1
            session._restart_history.append(time.monotonic())
            return attempts == 3

        with patch.object(
            WebShellSession,
            "_restart_children",
            side_effect=fail_twice_then_recover,
        ):
            self.assertTrue(session._restart_children_until_ready())

        self.assertEqual(attempts, 3)

    def test_failed_child_replacements_stop_at_the_bounded_retry_limit(self) -> None:
        session = object.__new__(WebShellSession)
        session._update_shutdown = None
        session._shutdown_requested = threading.Event()
        session._lock = threading.Lock()
        session._closed = False
        session._restart_history = deque()
        attempts = 0

        def fail(*, consume_restart_budget: bool = True) -> bool:
            nonlocal attempts
            self.assertTrue(consume_restart_budget)
            attempts += 1
            session._restart_history.append(time.monotonic())
            return False

        with patch.object(WebShellSession, "_restart_children", side_effect=fail):
            self.assertFalse(session._restart_children_until_ready())

        self.assertEqual(attempts, 3)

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
            listeners = [_FakeListener(shell_port), _FakeListener(core_port)]
            sink_calls = 0

            def fail_sink(_launch: TrustedWebShellLaunch) -> None:
                nonlocal sink_calls
                sink_calls += 1
                raise OSError("stdout unavailable")

            with (
                patch(
                    "branespace.app.runtime.web_shell.supervisor.bind_installed_runtime_control",
                    return_value=_FakeControlListener(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.verify_web_shell_release",
                    return_value=Mock(),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.materialize_verified_web_shell",
                    return_value=materialized,
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._reserve_loopback_listener",
                    side_effect=listeners,
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_core",
                    return_value=(core, 1001),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_core_ready_v2_frame",
                    return_value=WebShellCoreReadyV2(
                        core_origin=f"http://127.0.0.1:{core_port}",
                        initial_trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                    ),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor._spawn_shell",
                    return_value=(shell, 1002),
                ),
                patch(
                    "branespace.app.runtime.web_shell.supervisor.receive_shell_ready_frame",
                ),
                patch("branespace.app.runtime.web_shell.supervisor._probe_shell"),
                patch("branespace.app.runtime.web_shell.processes.CORE_SHUTDOWN_SECONDS", 0.1),
                patch(
                    "branespace.app.runtime.web_shell.processes.WEB_SHELL_SHUTDOWN_SECONDS",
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
            patch("branespace.app.runtime.web_shell.processes._close_quietly") as close,
            patch(
                "branespace.app.runtime.web_shell.processes._settle_child",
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


if __name__ == "__main__":
    unittest.main()
