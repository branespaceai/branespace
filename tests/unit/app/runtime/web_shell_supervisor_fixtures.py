"""Child-process and listener fixtures for Web Shell supervision tests."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from itertools import chain, repeat
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.web_shell.processes import (
    WebShellLaunchSpec,
    _child,
    _shutdown_children,
)
from branespace.app.runtime.web_shell.protocol import (
    WebShellCoreReadyV2,
    receive_core_ready_v2_frame,
    send_core_ready_v2_frame,
)
from branespace.app.runtime.web_shell.release_custody import MaterializedWebShell
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home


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
    ensure_home(root / "home")
    # These supervised-pair unit fixtures represent an existing home. Blank
    # setup has its own listener/authority transition scenarios.
    (root / "home" / "config" / "supervisor-fixture").write_text("existing")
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


class _RejectingControlSocket:
    def accept(self):
        raise OSError("closed")


class _FakeControlListener:
    def __init__(self) -> None:
        self.socket = _RejectingControlSocket()
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _paired_frame_after(
    delay: float, _descriptor: int, *, shell_origin: str, timeout_seconds: float
):
    read_fd, write_fd = os.pipe()
    send_core_ready_v2_frame(
        write_fd,
        WebShellCoreReadyV2(core_origin="http://127.0.0.1:49153", initial_trusted_launch=None),
    )
    with patch("branespace.app.runtime.web_shell.protocol.time") as clock:
        clock.monotonic.side_effect = chain((0.0,), repeat(delay))
        return receive_core_ready_v2_frame(
            read_fd, shell_origin=shell_origin, timeout_seconds=timeout_seconds
        )


@contextmanager
def _stubbed_release_launch(root: Path):
    materialized_root = root / f"materialized-{uuid4().hex}"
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
    ):
        yield


@contextmanager
def _paired_restart(case: TestCase):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        app_home = ensure_home(root / "home")
        metadata = InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued()
        persist_installed_runtime_metadata(app_home, metadata)
        core = _sleeping_child("Core")
        shell = None
        case.addCleanup(_shutdown_children, [core])

        def start_shell(*_args, **_kwargs):
            nonlocal shell
            case.assertIsNone(shell)
            shell = _sleeping_child("Shell")
            case.addCleanup(_shutdown_children, [shell])
            return shell, 1002

        with (
            _stubbed_release_launch(root),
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
                side_effect=start_shell,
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
            case.assertEqual(reserve.call_args_list[0].args, (49152,))
            case.assertEqual(reserve.call_args_list[0].kwargs, {"reuse_address": True})
        case.assertFalse(spawn_core.call_args.kwargs["issue_initial_pairing"])
        case.assertEqual(load_installed_runtime_metadata(app_home), metadata)
        case.assertIsNotNone(core.process.poll())
        if shell is not None:
            case.assertIsNotNone(shell.process.poll())
