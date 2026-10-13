"""Child-process and listener fixtures for Web Shell supervision tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from branespace.app.runtime.web_shell.processes import (
    _child,
)
from branespace.app.runtime.web_shell.supervisor import (
    WebShellLaunchSpec,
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
