"""One current-user launchd job, never a system/root service."""

from __future__ import annotations

import os
import plistlib
import subprocess
import time

from .files import DesktopServiceError, read_bytes, write_bytes
from .selection import DesktopSelection, ServicePaths


def definition(paths: ServicePaths, selection: DesktopSelection) -> bytes:
    return plistlib.dumps(
        {
            "Label": paths.label,
            "ProgramArguments": [
                str(selection.interpreter),
                "-I",
                "-B",
                "-m",
                "branespace",
                "shell",
                "service",
                "run",
                "--home",
                str(paths.home),
            ],
            "WorkingDirectory": "/",
            "EnvironmentVariables": {
                "HOME": str(paths.user_home),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
            },
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "ThrottleInterval": 10,
            "ExitTimeOut": 240,
            "ProcessType": "Background",
            "LimitLoadToSessionType": "Aqua",
            "Umask": 0o077,
        },
        sort_keys=True,
    )


class LaunchAgent:
    def __init__(self, paths: ServicePaths):
        self.paths = paths
        self.domain = f"gui/{os.getuid()}"
        self.target = f"{self.domain}/{paths.label}"

    def command(self, *arguments: str, timeout: float = 15) -> int:
        try:
            return subprocess.run(
                ["/bin/launchctl", *arguments],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            ).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DesktopServiceError("service_operation_unverified") from exc

    def registered(self) -> bool:
        if self.command("print", self.target) == 0:
            return True
        if self.command("print", self.domain) != 0:
            raise DesktopServiceError("service_manager_unavailable")
        return False

    def require_definition(self, selection: DesktopSelection) -> None:
        if read_bytes(self.paths.plist) != definition(self.paths, selection):
            raise DesktopServiceError("registration_changed")

    def publish(self, selection: DesktopSelection) -> None:
        write_bytes(self.paths.plist, definition(self.paths, selection))

    def enabled(self) -> bool:
        # As before, this describes the saved plist, not OS background-item overrides.
        return True

    def remove(self) -> None:
        read_bytes(self.paths.plist)
        self.paths.plist.unlink()

    def start(self) -> None:
        if self.registered():
            result = self.command("kickstart", self.target)
        else:
            result = self.command("bootstrap", self.domain, str(self.paths.plist))
        if result != 0 or not self.registered():
            raise DesktopServiceError("service_start_unverified")

    def stop(self) -> None:
        if not self.registered():
            return
        deadline = time.monotonic() + 250
        self.command("bootout", self.target, timeout=250)
        # bootout may return while launchd is still settling the job. Observe
        # removal without issuing a second stop or treating acceptance as success.
        while self.registered():
            if time.monotonic() >= deadline:
                raise DesktopServiceError("service_stop_unverified")
            time.sleep(0.1)
