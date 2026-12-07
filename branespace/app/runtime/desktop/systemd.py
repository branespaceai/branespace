"""One current-user systemd unit; no system service or lingering enrollment."""

from __future__ import annotations

import os
import shlex
import stat
import subprocess
import time
from pathlib import Path

from .files import DesktopServiceError, directory, read_bytes, write_bytes
from .inputs import native_executable
from .selection import DesktopSelection, ServicePaths, load

_PROPERTIES = (
    "LoadState",
    "FragmentPath",
    "DropInPaths",
    "NeedDaemonReload",
    "ActiveState",
    "SubState",
    "MainPID",
    "ControlGroup",
)


def _quote(value: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise DesktopServiceError("invalid_selection")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def linux_session_bus_environment(runtime_root: Path | None = None) -> dict[str, str]:
    """Resolve the current unprivileged user's private local systemd session bus."""
    if os.name != "posix" or not hasattr(os, "getuid"):
        return {}
    uid = os.getuid()
    if uid == 0 or uid != os.geteuid() or os.getgid() != os.getegid():
        return {}
    runtime = (Path("/run/user") if runtime_root is None else runtime_root) / str(uid)
    try:
        runtime_stat = runtime.lstat()
    except OSError:
        return {}
    if (
        not stat.S_ISDIR(runtime_stat.st_mode)
        or runtime_stat.st_uid != uid
        or stat.S_IMODE(runtime_stat.st_mode) != 0o700
    ):
        return {}
    result = {"XDG_RUNTIME_DIR": str(runtime)}
    bus = runtime / "bus"
    try:
        bus_stat = bus.lstat()
    except OSError:
        return result
    if stat.S_ISSOCK(bus_stat.st_mode) and bus_stat.st_uid == uid:
        result["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"
    return result


def _native_launcher(selection: DesktopSelection) -> Path | None:
    if (
        selection.interpreter.parent.name != "bin"
        or selection.interpreter.parent.parent.name != "runtime"
    ):
        # Explicit source/venv service fixtures have no distributed application
        # lease. A packaged runtime must never fall back after a missing entry.
        return None
    application = selection.spec.compatibility_record_path.parent.parent
    if (
        selection.interpreter != application / "runtime/bin/python3.14"
        or selection.spec.compatibility_record_path.parent.name != "release"
    ):
        raise DesktopServiceError("invalid_app_bundle")
    return application / "bin/branespace"


def _require_launch_inputs(selection: DesktopSelection) -> None:
    executable = _native_launcher(selection)
    if executable is not None:
        native_executable(executable, magic={b"\x7fELF"})


def definition(paths: ServicePaths, selection: DesktopSelection) -> bytes:
    executable = _native_launcher(selection)
    entry = (
        [str(executable)]
        if executable is not None
        else [str(selection.interpreter), "-I", "-B", "-m", "branespace"]
    )
    arguments = [
        *entry,
        "shell",
        "service",
        "run",
        "--home",
        str(paths.home),
    ]
    # ':' suppresses environment expansion in ExecStart; '%' is escaped above.
    # No shell interprets the selected paths, including spaces, '$' and quotes.
    return (
        "\n".join(
            [
                "[Unit]",
                "Description=Branespace personal instance",
                "StartLimitIntervalSec=60",
                "StartLimitBurst=3",
                "",
                "[Service]",
                "Type=exec",
                "ExecStart=:" + " ".join(_quote(value) for value in arguments),
                "WorkingDirectory=/",
                "Environment=" + _quote("HOME=" + str(paths.user_home)),
                "Environment=PATH=/usr/local/bin:/usr/bin:/bin",
                "Restart=on-failure",
                "RestartSec=10",
                "TimeoutStopSec=240",
                "TimeoutStopFailureMode=terminate",
                "KillMode=mixed",
                "SendSIGKILL=no",
                "UMask=0077",
                "StandardInput=null",
                "StandardOutput=null",
                "StandardError=null",
                "",
                "[Install]",
                "WantedBy=default.target",
                "",
            ]
        )
    ).encode()


class SystemdUserService:
    def __init__(self, paths: ServicePaths):
        self.paths = paths
        self.target = paths.unit.name

    def _timeout_mask(self) -> Path:
        return self.paths.unit.with_name(self.target + ".d") / "10-timeout-abort.conf"

    def _inspect_timeout_mask(self) -> bool:
        """The sole owned drop-in is empty; it grants no extra command or setting."""
        mask = self._timeout_mask()
        try:
            directory(mask.parent, private=True)
        except FileNotFoundError:
            return False
        if any(path.name != mask.name for path in mask.parent.iterdir()):
            raise DesktopServiceError("registration_changed")
        try:
            raw = read_bytes(mask)
        except FileNotFoundError:
            return False
        if raw:
            raise DesktopServiceError("registration_changed")
        return True

    def _require_dropins(self, value: str) -> None:
        present = self._inspect_timeout_mask()
        try:
            paths = shlex.split(value)
        except ValueError as error:
            raise DesktopServiceError("registration_changed") from error
        if paths and (not present or paths != [str(self._timeout_mask())]):
            raise DesktopServiceError("registration_changed")

    def _command(self, program: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        # Connect only to this user's local manager, never an ambient remote bus.
        runtime = f"/run/user/{os.getuid()}"
        try:
            return subprocess.run(
                [program, *arguments],
                env={
                    "HOME": str(self.paths.user_home),
                    "PATH": "/usr/bin:/bin",
                    "XDG_RUNTIME_DIR": runtime,
                    "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
                    "LC_ALL": "C",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DesktopServiceError("service_operation_unverified") from exc

    def command(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return self._command("/usr/bin/systemctl", "--user", "--no-pager", *arguments)

    def require_login_profile(self) -> None:
        result = self._command(
            "/usr/bin/loginctl", "show-user", str(os.getuid()), "--property=Linger", "--value"
        )
        if result.returncode != 0:
            raise DesktopServiceError("service_manager_unavailable")
        if result.stdout.strip() != "no":
            raise DesktopServiceError("service_lingering_unsupported")

    def _checked(self, *arguments: str) -> None:
        if self.command(*arguments).returncode != 0:
            raise DesktopServiceError("service_operation_unverified")

    def _state(self) -> dict[str, str]:
        result = self.command("show", "--property=" + ",".join(_PROPERTIES), "--", self.target)
        if result.returncode != 0 or len(result.stdout) > 64 * 1024:
            raise DesktopServiceError("service_manager_unavailable")
        values = {}
        for line in result.stdout.splitlines():
            key, separator, value = line.partition("=")
            if not separator or key not in _PROPERTIES or key in values:
                raise DesktopServiceError("service_operation_unverified")
            values[key] = value
        if set(values) != set(_PROPERTIES):
            raise DesktopServiceError("service_operation_unverified")
        return values

    def registered(self) -> bool:
        return self._state()["LoadState"] == "loaded"

    def enabled(self) -> bool:
        result = self.command("is-enabled", "--", self.target)
        if result.returncode == 0 and result.stdout.strip() == "enabled":
            return True
        if result.returncode == 1 and result.stdout.strip() == "disabled":
            return False
        raise DesktopServiceError("registration_changed")

    def require_definition(self, selection: DesktopSelection) -> None:
        if read_bytes(self.paths.unit) != definition(self.paths, selection):
            raise DesktopServiceError("registration_changed")
        state = self._state()
        self._require_dropins(state["DropInPaths"])
        if (
            state["LoadState"] != "loaded"
            or state["FragmentPath"] != str(self.paths.unit)
            or state["NeedDaemonReload"] != "no"
        ):
            raise DesktopServiceError("registration_changed")

    def publish(self, selection: DesktopSelection) -> None:
        _require_launch_inputs(selection)
        self.require_login_profile()
        # Fedora supplies a global abort-on-timeout drop-in. Mask only that
        # basename for this instance, preserving our existing shutdown policy.
        # Other inherited or per-instance drop-ins still fail exact readback.
        mask = self._timeout_mask()
        self._inspect_timeout_mask()
        directory(mask.parent, private=True, create=True)
        write_bytes(mask, b"")
        write_bytes(self.paths.unit, definition(self.paths, selection))
        self._checked("daemon-reload")
        self.require_definition(selection)
        self._checked("enable", "--", self.target)
        if not self.enabled():
            raise DesktopServiceError("registration_changed")

    def start(self) -> None:
        _require_launch_inputs(load(self.paths))
        self.require_login_profile()
        state = self._state()
        if (
            state["ActiveState"] not in {"inactive", "failed"}
            or state["MainPID"] != "0"
            or state["ControlGroup"]
        ):
            raise DesktopServiceError("service_start_unverified")
        # Explicit operator retry may clear systemd's own failed-exec limit.
        result = self.command("reset-failed", "--", self.target)
        if result.returncode != 0:
            # A disabled, stopped unit may be garbage-collected between show
            # and reset-failed. Only an observed empty inactive unit permits
            # start to load it again; an unavailable manager still fails closed.
            state = self._state()
            if (
                state["LoadState"] != "loaded"
                or state["FragmentPath"] != str(self.paths.unit)
                or state["ActiveState"] != "inactive"
                or state["MainPID"] != "0"
                or state["ControlGroup"]
            ):
                raise DesktopServiceError("service_operation_unverified")
        self._checked("start", "--", self.target)

    def stop(self) -> None:
        self._checked("stop", "--no-block", "--", self.target)
        deadline = time.monotonic() + 250
        while True:
            state = self._state()
            if (
                state["ActiveState"] in {"inactive", "failed"}
                and state["MainPID"] == "0"
                and not state["ControlGroup"]
            ):
                return
            if time.monotonic() >= deadline:
                raise DesktopServiceError("service_stop_unverified")
            time.sleep(0.1)

    def remove(self) -> None:
        self._inspect_timeout_mask()
        try:
            read_bytes(self.paths.unit)
        except FileNotFoundError:
            present = False
            self.require_stopped_without_file()
        else:
            present = True
        # Native disable also removes dangling startup links when an earlier
        # attempt deleted the unit but lost its daemon-reload acknowledgment.
        self._checked("disable", "--", self.target)
        self._require_disabled()
        if present:
            self.paths.unit.unlink()
        mask = self._timeout_mask()
        if self._inspect_timeout_mask():
            mask.unlink()
        if mask.parent.exists():
            mask.parent.rmdir()
        self._checked("daemon-reload")
        self.require_stopped_without_file()
        state = self._state()
        if (
            state["LoadState"] != "not-found"
            or state["FragmentPath"]
            or state["NeedDaemonReload"] != "no"
        ):
            raise DesktopServiceError("service_operation_unverified")
        self._require_disabled()

    def require_stopped(self, selection: DesktopSelection) -> None:
        """Read-only proof before retirement; never signal an unsettled service."""
        self.require_definition(selection)
        state = self._state()
        if (
            state["ActiveState"] not in {"inactive", "failed"}
            or state["MainPID"] != "0"
            or state["ControlGroup"]
        ):
            raise DesktopServiceError("service_stop_unverified")

    def require_retirement_ready(self, selection: DesktopSelection) -> None:
        self.require_stopped(selection)

    def settle_retirement(self, selection: DesktopSelection) -> None:
        # The retained runtime protocol already stopped running instances.
        # Systemd removal owns native disable/reload after this read-only proof.
        self.require_stopped(selection)

    def _require_disabled(self) -> None:
        result = self.command("is-enabled", "--", self.target)
        if (result.returncode, result.stdout.strip()) not in {
            (1, "disabled"),
            (4, "not-found"),
        }:
            raise DesktopServiceError("registration_changed")

    def require_stopped_without_file(self) -> None:
        """No effect: allow a removal retry only after actual native settlement."""
        try:
            read_bytes(self.paths.unit)
        except FileNotFoundError:
            pass
        else:
            raise DesktopServiceError("registration_changed")
        state = self._state()
        self._require_dropins(state["DropInPaths"])
        if state["LoadState"] not in {"loaded", "not-found"} or state["FragmentPath"] not in {
            "",
            str(self.paths.unit),
        }:
            raise DesktopServiceError("registration_changed")
        if (
            state["ActiveState"] not in {"inactive", "failed"}
            or state["MainPID"] != "0"
            or state["ControlGroup"]
        ):
            raise DesktopServiceError("service_stop_unverified")

    def require_absent(self) -> None:
        """Check the current user's manager for an orphaned or cached login unit."""
        state = self._state()
        if (
            state["LoadState"] != "not-found"
            or state["FragmentPath"]
            or state["DropInPaths"]
            or state["NeedDaemonReload"] != "no"
            or state["ActiveState"] != "inactive"
            or state["MainPID"] != "0"
            or state["ControlGroup"]
        ):
            raise DesktopServiceError("registration_changed")
