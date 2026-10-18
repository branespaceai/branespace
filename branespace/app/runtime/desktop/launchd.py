"""One current-user launchd job, never a system/root service."""

from __future__ import annotations

import os
import plistlib
import stat
import subprocess
import time
from pathlib import Path

from .files import DesktopServiceError, read_bytes, write_bytes
from .inputs import directory as application_directory
from .selection import DesktopSelection, ServicePaths, load


def _native_launcher(selection: DesktopSelection) -> Path | None:
    resources = selection.spec.compatibility_record_path.parent.parent
    contents = resources.parent
    bundle = contents.parent
    packaged = any(path.suffix.casefold() == ".app" for path in selection.interpreter.parents)
    if not packaged and bundle.suffix.casefold() != ".app":
        # Explicit source/venv service fixtures retain their existing entry.
        # They do not become a guarded application distribution by doing so.
        return None
    if (
        resources.name != "Resources"
        or contents.name != "Contents"
        or bundle.suffix.casefold() != ".app"
        or selection.interpreter != resources / "runtime/bin/python3.14"
    ):
        raise DesktopServiceError("invalid_app_bundle")
    return contents / "MacOS/BranespaceCLI"


def _require_launch_inputs(selection: DesktopSelection) -> None:
    executable = _native_launcher(selection)
    if executable is None:
        return
    try:
        application_directory(executable.parent)
        descriptor = os.open(executable, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_nlink != 1
                or before.st_uid not in {0, os.getuid()}
                or before.st_mode & 0o6022
                or not before.st_mode & 0o111
                or not 4 <= before.st_size <= 16 * 1024 * 1024
            ):
                raise DesktopServiceError("invalid_app_bundle")
            if stream.read(4) not in {
                b"\xcf\xfa\xed\xfe",
                b"\xfe\xed\xfa\xcf",
                b"\xca\xfe\xba\xbe",
                b"\xbe\xba\xfe\xca",
                b"\xca\xfe\xba\xbf",
                b"\xbf\xba\xfe\xca",
            }:
                raise DesktopServiceError("invalid_app_bundle")
            after = os.fstat(stream.fileno())
            if any(
                getattr(before, key) != getattr(after, key)
                for key in (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_uid",
                    "st_nlink",
                    "st_size",
                    "st_mtime_ns",
                    "st_ctime_ns",
                )
            ):
                raise DesktopServiceError("invalid_app_bundle")
    except OSError as exc:
        raise DesktopServiceError("invalid_app_bundle") from exc


def _entry(selection: DesktopSelection) -> list[str]:
    launcher = _native_launcher(selection)
    return (
        [str(launcher)]
        if launcher is not None
        else [str(selection.interpreter), "-I", "-B", "-m", "branespace"]
    )


def definition(paths: ServicePaths, selection: DesktopSelection) -> bytes:
    return plistlib.dumps(
        {
            "Label": paths.label,
            "ProgramArguments": [
                *_entry(selection),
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
        _require_launch_inputs(selection)
        write_bytes(self.paths.plist, definition(self.paths, selection))

    def enabled(self) -> bool:
        # As before, this describes the saved plist, not OS background-item overrides.
        return True

    def remove(self) -> None:
        read_bytes(self.paths.plist)
        self.paths.plist.unlink()

    def start(self) -> None:
        _require_launch_inputs(load(self.paths))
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
