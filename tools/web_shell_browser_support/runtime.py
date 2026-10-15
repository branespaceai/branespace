"""Exact Safari runtime coordinates and detached process-group custody."""

from __future__ import annotations

import hashlib
import math
import os
import plistlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from tools.release_foundation import _process_custody as _custody
from tools.release_foundation.errors import ReleaseValidationError

SAFARIDRIVER_PATH: Final = Path("/usr/bin/safaridriver")
SAFARI_BUNDLE_PATH: Final = Path("/Applications/Safari.app")
SAFARI_INFO_PLIST: Final = SAFARI_BUNDLE_PATH / "Contents/Info.plist"
SAFARI_EXECUTABLE: Final = SAFARI_BUNDLE_PATH / "Contents/MacOS/Safari"
MAX_COMMAND_TIMEOUT_SECONDS: Final = 60.0
MAX_STARTUP_TIMEOUT_SECONDS: Final = 120.0
MAX_CLEANUP_SECONDS: Final = 30.0
_MAX_PLIST_BYTES: Final = 1024 * 1024
_MAX_EXECUTABLE_BYTES: Final = 512 * 1024 * 1024
_MAX_VERSION_BYTES: Final = 4096
_MAX_COORDINATE_BYTES: Final = 256
_POLL_SECONDS: Final = 0.01
_SUPERVISOR_POLL_SECONDS: Final = 0.05


class WebShellBrowserError(RuntimeError):
    """A secret-safe Safari/WebDriver qualification failure."""


@dataclass(frozen=True, slots=True)
class SafariRuntimeCoordinates:
    """Fixed-path executable identities and product versions for one Safari run."""

    safaridriver_path: str
    safaridriver_resolved_path: str
    safaridriver_mode: str
    safaridriver_uid: int
    safaridriver_gid: int
    safaridriver_size: int
    safaridriver_device: int
    safaridriver_inode: int
    safaridriver_binary_sha256: str
    safaridriver_version: str
    safaridriver_version_output_sha256: str
    safari_bundle_path: str
    safari_executable_path: str
    safari_executable_resolved_path: str
    safari_executable_mode: str
    safari_executable_uid: int
    safari_executable_gid: int
    safari_executable_size: int
    safari_executable_device: int
    safari_executable_inode: int
    safari_executable_sha256: str
    safari_bundle_identifier: str
    safari_version: str
    safari_build: str
    safari_info_plist_sha256: str

    def as_dict(self) -> dict[str, str | int]:
        return {
            "safaridriver_path": self.safaridriver_path,
            "safaridriver_resolved_path": self.safaridriver_resolved_path,
            "safaridriver_mode": self.safaridriver_mode,
            "safaridriver_uid": self.safaridriver_uid,
            "safaridriver_gid": self.safaridriver_gid,
            "safaridriver_size": self.safaridriver_size,
            "safaridriver_device": self.safaridriver_device,
            "safaridriver_inode": self.safaridriver_inode,
            "safaridriver_binary_sha256": self.safaridriver_binary_sha256,
            "safaridriver_version": self.safaridriver_version,
            "safaridriver_version_output_sha256": self.safaridriver_version_output_sha256,
            "safari_bundle_path": self.safari_bundle_path,
            "safari_executable_path": self.safari_executable_path,
            "safari_executable_resolved_path": self.safari_executable_resolved_path,
            "safari_executable_mode": self.safari_executable_mode,
            "safari_executable_uid": self.safari_executable_uid,
            "safari_executable_gid": self.safari_executable_gid,
            "safari_executable_size": self.safari_executable_size,
            "safari_executable_device": self.safari_executable_device,
            "safari_executable_inode": self.safari_executable_inode,
            "safari_executable_sha256": self.safari_executable_sha256,
            "safari_bundle_identifier": self.safari_bundle_identifier,
            "safari_version": self.safari_version,
            "safari_build": self.safari_build,
            "safari_info_plist_sha256": self.safari_info_plist_sha256,
        }


@dataclass(frozen=True, slots=True)
class _ExecutableSnapshot:
    fixed_path: str
    resolved_path: str
    mode: str
    uid: int
    gid: int
    size: int
    device: int
    inode: int
    sha256: str


@dataclass(slots=True)
class _AcquisitionState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    ready: threading.Event = field(default_factory=threading.Event)
    process: subprocess.Popen[bytes] | None = None
    error: BaseException | None = None
    cancelled: bool = False


def capture_safari_runtime_coordinates(*, timeout_seconds: float = 5.0) -> SafariRuntimeCoordinates:
    """Capture stable fixed-path executable identities and Safari versions."""

    timeout = validated_timeout(
        timeout_seconds,
        maximum=MAX_COMMAND_TIMEOUT_SECONDS,
        label="Safari coordinate capture",
    )
    driver = _snapshot_executable(SAFARIDRIVER_PATH, label="safaridriver executable")
    safari = _snapshot_executable(SAFARI_EXECUTABLE, label="Safari executable")
    plist_bytes = _read_bounded_regular_file(
        SAFARI_INFO_PLIST,
        maximum_bytes=_MAX_PLIST_BYTES,
        label="Safari version metadata",
    )
    try:
        metadata = plistlib.loads(plist_bytes)
    except ValueError, TypeError, plistlib.InvalidFileException:
        raise WebShellBrowserError("Safari version metadata is malformed") from None
    if not isinstance(metadata, dict):
        raise WebShellBrowserError("Safari version metadata is malformed")
    bundle_identifier = _required_coordinate(metadata, "CFBundleIdentifier")
    safari_version = _required_coordinate(metadata, "CFBundleShortVersionString")
    safari_build = _required_coordinate(metadata, "CFBundleVersion")
    if bundle_identifier != "com.apple.Safari":
        raise WebShellBrowserError("Safari bundle identity is unsupported")
    version_bytes = _capture_safaridriver_version(timeout_seconds=timeout)
    try:
        driver_version = version_bytes.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise WebShellBrowserError("safaridriver version output is invalid") from None
    if not valid_coordinate(driver_version) or safari_version not in driver_version:
        raise WebShellBrowserError("safaridriver version output is invalid")
    driver_after = _snapshot_executable(SAFARIDRIVER_PATH, label="safaridriver executable")
    safari_after = _snapshot_executable(SAFARI_EXECUTABLE, label="Safari executable")
    plist_after = _read_bounded_regular_file(
        SAFARI_INFO_PLIST,
        maximum_bytes=_MAX_PLIST_BYTES,
        label="Safari version metadata",
    )
    if driver_after != driver or safari_after != safari or plist_after != plist_bytes:
        raise WebShellBrowserError("Safari runtime changed during coordinate capture")
    return SafariRuntimeCoordinates(
        safaridriver_path=driver.fixed_path,
        safaridriver_resolved_path=driver.resolved_path,
        safaridriver_mode=driver.mode,
        safaridriver_uid=driver.uid,
        safaridriver_gid=driver.gid,
        safaridriver_size=driver.size,
        safaridriver_device=driver.device,
        safaridriver_inode=driver.inode,
        safaridriver_binary_sha256=driver.sha256,
        safaridriver_version=driver_version,
        safaridriver_version_output_sha256=(f"sha256:{hashlib.sha256(version_bytes).hexdigest()}"),
        safari_bundle_path=str(SAFARI_BUNDLE_PATH),
        safari_executable_path=safari.fixed_path,
        safari_executable_resolved_path=safari.resolved_path,
        safari_executable_mode=safari.mode,
        safari_executable_uid=safari.uid,
        safari_executable_gid=safari.gid,
        safari_executable_size=safari.size,
        safari_executable_device=safari.device,
        safari_executable_inode=safari.inode,
        safari_executable_sha256=safari.sha256,
        safari_bundle_identifier=bundle_identifier,
        safari_version=safari_version,
        safari_build=safari_build,
        safari_info_plist_sha256=f"sha256:{hashlib.sha256(plist_bytes).hexdigest()}",
    )


def start_detached_process(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    stdin: int,
    stdout: int,
    stderr: int,
    timeout_seconds: float,
) -> subprocess.Popen[bytes]:
    """Acquire one detached process without losing a late child on cancellation."""

    timeout = validated_timeout(
        timeout_seconds,
        maximum=MAX_COMMAND_TIMEOUT_SECONDS,
        label="process acquisition",
    )
    if not arguments or any(type(value) is not str or "\0" in value for value in arguments):
        raise WebShellBrowserError("process arguments are invalid")
    _require_retained_process_support()
    state = _AcquisitionState()

    def acquire() -> None:
        process: subprocess.Popen[bytes] | None = None
        error: BaseException | None = None
        try:
            process = subprocess.Popen(
                tuple(arguments),
                cwd=cwd,
                env=dict(environment),
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                close_fds=True,
                start_new_session=True,
                umask=0o077,
            )
        except BaseException as exc:
            error = exc
        with state.lock:
            late = state.cancelled
            if not late:
                state.process = process
                state.error = error
        state.ready.set()
        if late and process is not None:
            with suppress(BaseException):
                terminate_process_group(process, grace_seconds=1.0)

    thread = threading.Thread(target=acquire, name="branespace-safari-popen", daemon=True)
    deadline = time.monotonic() + timeout
    try:
        thread.start()
        state.ready.wait(timeout=max(0.0, deadline - time.monotonic()))
    except BaseException:
        process = _cancel_acquisition(state)
        if process is not None:
            with suppress(BaseException):
                terminate_process_group(process, grace_seconds=1.0)
        raise
    with state.lock:
        if state.process is not None and time.monotonic() < deadline:
            return state.process
        process = state.process
        error = state.error
        state.process = None
        state.cancelled = True
    if process is not None:
        with suppress(BaseException):
            terminate_process_group(process, grace_seconds=1.0)
    if error is not None:
        if not isinstance(error, Exception):
            raise error
        raise WebShellBrowserError("process could not start") from None
    raise WebShellBrowserError("process acquisition outcome is unknown")


def create_private_workspace(prefix: str) -> Path:
    workspace: Path | None = None
    try:
        workspace = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
        os.chmod(workspace, 0o700)
        for relative in ("home", "tmp"):
            workspace.joinpath(relative).mkdir(mode=0o700)
        return workspace
    except OSError:
        if workspace is not None:
            with suppress(OSError):
                shutil.rmtree(workspace)
        raise WebShellBrowserError(
            "Safari WebDriver private workspace could not be created"
        ) from None


def remove_private_workspace(workspace: Path) -> None:
    try:
        shutil.rmtree(workspace)
    except FileNotFoundError:
        return
    except OSError:
        raise WebShellBrowserError(
            "Safari WebDriver private workspace could not be removed"
        ) from None


def closed_environment(workspace: Path) -> dict[str, str]:
    return {
        "HOME": str(workspace / "home"),
        "LANG": "C",
        "LC_ALL": "C",
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(workspace / "tmp"),
    }


def supervise_safaridriver(parent_pid_text: str, port_text: str, workspace_text: str) -> int:
    """Run safaridriver in this detached group and enforce parent-death custody."""

    try:
        parent_pid = int(parent_pid_text)
        port = validated_port(int(port_text))
        workspace = Path(workspace_text)
    except ValueError, WebShellBrowserError:
        return 2
    return supervise_driver_process(
        parent_pid=parent_pid,
        workspace=workspace,
        arguments=(str(SAFARIDRIVER_PATH), "--port", str(port)),
    )


def supervise_driver_process(*, parent_pid: int, workspace: Path, arguments: Sequence[str]) -> int:
    """Retain a concrete browser driver's group until its caller or driver exits."""
    if (
        parent_pid <= 1
        or os.getppid() != parent_pid
        or os.getpgrp() != os.getpid()
        or not valid_private_workspace(workspace)
    ):
        return 2
    try:
        process = subprocess.Popen(
            arguments,
            cwd=workspace,
            env=closed_environment(workspace),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=False,
            umask=0o077,
        )
    except OSError:
        return 2
    while True:
        return_code = process.poll()
        if return_code is not None:
            return return_code
        if os.getppid() != parent_pid:
            try:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            except OSError:
                os._exit(2)
            os._exit(2)
        time.sleep(_SUPERVISOR_POLL_SECONDS)


def supervise_safaridriver_version(parent_pid_text: str, workspace_text: str) -> int:
    """Run the fixed version probe with the same parent-death group custody."""

    try:
        parent_pid = int(parent_pid_text)
        workspace = Path(workspace_text)
    except ValueError:
        return 2
    return _supervise_version_process(
        parent_pid=parent_pid,
        workspace=workspace,
        arguments=(str(SAFARIDRIVER_PATH), "--version"),
    )


def valid_private_workspace(workspace: Path) -> bool:
    if not workspace.is_absolute():
        return False
    try:
        named = workspace.lstat()
        resolved = workspace.resolve(strict=True)
        children = tuple(workspace.joinpath(name).lstat() for name in ("home", "tmp"))
    except OSError:
        return False
    return (
        resolved == workspace
        and _private_directory(named)
        and all(_private_directory(child) for child in children)
    )


def terminate_process_group(
    process: subprocess.Popen[bytes],
    *,
    grace_seconds: float,
) -> None:
    grace = validated_timeout(
        grace_seconds,
        maximum=MAX_CLEANUP_SECONDS,
        label="safaridriver cleanup",
    )
    if process.returncode is not None:
        raise WebShellBrowserError("safaridriver process group custody was lost")
    leader = _observe_retained_process(process)
    if leader is None:
        leader = _signal_and_wait_for_retained_process(
            process,
            signal.SIGTERM,
            deadline=time.monotonic() + grace,
        )
    if leader is None:
        leader = _signal_and_wait_for_retained_process(
            process,
            signal.SIGKILL,
            deadline=time.monotonic() + grace,
        )
    if leader is None:
        raise WebShellBrowserError("safaridriver process group did not drain")
    try:
        _custody.complete_process(
            process,
            leader=leader,
            label="safaridriver",
        )
    except ReleaseValidationError:
        raise WebShellBrowserError("safaridriver process group cleanup failed") from None


def process_has_exited(process: subprocess.Popen[bytes]) -> bool:
    """Observe the retained detached leader without releasing its PID/PGID."""

    return _observe_retained_process(process) is not None


def validated_port(port: int) -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise WebShellBrowserError("safaridriver port is invalid")
    return port


def validated_timeout(value: float, *, maximum: float, label: str) -> float:
    if type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= maximum:
        raise WebShellBrowserError(f"{label} timeout is invalid")
    return float(value)


def valid_coordinate(value: object) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > _MAX_COORDINATE_BYTES
    ):
        return False
    return all(character.isprintable() and character not in "\r\n\x00" for character in value)


def _capture_safaridriver_version(*, timeout_seconds: float) -> bytes:
    from tools.release_foundation.process import run_captured_process_bytes

    workspace = create_private_workspace("branespace-safaridriver-version-")
    try:
        try:
            result = run_captured_process_bytes(
                (
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(Path(__file__).resolve().parent / "web_shell_browser.py"),
                    "--version-worker",
                    str(os.getpid()),
                    str(workspace),
                ),
                cwd=workspace,
                environment=closed_environment(workspace),
                timeout_seconds=timeout_seconds,
                label="safaridriver version",
                maximum_bytes=_MAX_VERSION_BYTES,
                capture_stderr=True,
                child_umask=0o077,
            )
        except ReleaseValidationError as exc:
            if str(exc) == "safaridriver version process acquisition outcome is unknown":
                raise WebShellBrowserError(
                    "safaridriver version process acquisition outcome is unknown"
                ) from None
            raise WebShellBrowserError("safaridriver version capture failed") from None
    except BaseException:
        with suppress(BaseException):
            remove_private_workspace(workspace)
        raise
    if not result:
        with suppress(BaseException):
            remove_private_workspace(workspace)
        raise WebShellBrowserError("safaridriver version output is unavailable")
    remove_private_workspace(workspace)
    return result


def _supervise_version_process(
    *,
    parent_pid: int,
    workspace: Path,
    arguments: Sequence[str],
) -> int:
    """Supervise one inherited-output probe; arguments are fixed by production callers."""

    if (
        parent_pid <= 1
        or os.getppid() != parent_pid
        or os.getpgrp() != os.getpid()
        or not valid_private_workspace(workspace)
        or not arguments
        or any(type(value) is not str or "\0" in value for value in arguments)
    ):
        return 2
    try:
        process = subprocess.Popen(
            tuple(arguments),
            cwd=workspace,
            env=closed_environment(workspace),
            stdin=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            close_fds=True,
            start_new_session=False,
            umask=0o077,
        )
    except OSError:
        return 2
    while True:
        return_code = process.poll()
        if return_code is not None:
            return return_code
        if os.getppid() != parent_pid:
            try:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            except OSError:
                os._exit(2)
            os._exit(2)
        time.sleep(_SUPERVISOR_POLL_SECONDS)


def _snapshot_executable(path: Path, *, label: str) -> _ExecutableSnapshot:
    try:
        named_before = path.lstat()
        resolved_before = path.resolve(strict=True)
        descriptor = os.open(
            resolved_before,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError:
        raise WebShellBrowserError(f"{label} is unavailable") from None
    try:
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != 0
            or stat.S_IMODE(before.st_mode) & 0o022
            or not stat.S_IMODE(before.st_mode) & 0o111
            or not 0 < before.st_size <= _MAX_EXECUTABLE_BYTES
        ):
            raise WebShellBrowserError(f"{label} identity is invalid")
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                raise WebShellBrowserError(f"{label} changed while hashing")
            digest.update(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise WebShellBrowserError(f"{label} changed while hashing")
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    try:
        named_after = path.lstat()
        resolved_after = path.resolve(strict=True)
    except OSError:
        raise WebShellBrowserError(f"{label} changed while hashing") from None
    if (
        _stat_identity(before) != _stat_identity(after)
        or _stat_identity(named_before) != _stat_identity(named_after)
        or resolved_before != resolved_after
    ):
        raise WebShellBrowserError(f"{label} changed while hashing")
    return _ExecutableSnapshot(
        fixed_path=str(path),
        resolved_path=str(resolved_before),
        mode=f"{stat.S_IMODE(before.st_mode):04o}",
        uid=before.st_uid,
        gid=before.st_gid,
        size=before.st_size,
        device=before.st_dev,
        inode=before.st_ino,
        sha256=f"sha256:{digest.hexdigest()}",
    )


def _read_bounded_regular_file(path: Path, *, maximum_bytes: int, label: str) -> bytes:
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= maximum_bytes:
            raise WebShellBrowserError(f"{label} is invalid")
        contents = bytearray()
        while len(contents) <= maximum_bytes:
            chunk = os.read(descriptor, min(64 * 1024, maximum_bytes + 1 - len(contents)))
            if not chunk:
                break
            contents.extend(chunk)
        after = os.fstat(descriptor)
    except WebShellBrowserError:
        raise
    except OSError:
        raise WebShellBrowserError(f"{label} is unavailable") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if (
        not contents
        or len(contents) > maximum_bytes
        or _stat_identity(before) != _stat_identity(after)
    ):
        raise WebShellBrowserError(f"{label} changed while reading")
    return bytes(contents)


def _required_coordinate(metadata: Mapping[str, object], key: str) -> str:
    value = metadata.get(key)
    if not valid_coordinate(value):
        raise WebShellBrowserError("Safari version metadata is malformed")
    return value


def _stat_identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_gid,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _private_directory(value: os.stat_result) -> bool:
    return (
        stat.S_ISDIR(value.st_mode)
        and value.st_uid == os.getuid()
        and stat.S_IMODE(value.st_mode) == 0o700
    )


def _cancel_acquisition(state: _AcquisitionState) -> subprocess.Popen[bytes] | None:
    with state.lock:
        if state.process is not None:
            return state.process
        state.cancelled = True
        return None


def _require_retained_process_support() -> None:
    try:
        _custody.require_support(label="safaridriver")
    except ReleaseValidationError:
        raise WebShellBrowserError("safaridriver process custody is unavailable") from None


def _observe_retained_process(
    process: subprocess.Popen[bytes],
) -> _custody.RetainedLeader | None:
    try:
        return _custody.observe_leader(process, label="safaridriver")
    except ReleaseValidationError:
        raise WebShellBrowserError("safaridriver process group custody was lost") from None


def _wait_for_retained_process(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
) -> _custody.RetainedLeader | None:
    while True:
        leader = _observe_retained_process(process)
        if leader is not None:
            return leader
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(_POLL_SECONDS, remaining))


def _signal_and_wait_for_retained_process(
    process: subprocess.Popen[bytes],
    signal_number: signal.Signals,
    *,
    deadline: float,
) -> _custody.RetainedLeader | None:
    try:
        os.killpg(process.pid, signal_number)
    except ProcessLookupError, PermissionError:
        leader = _observe_retained_process(process)
        if leader is not None:
            return leader
        raise WebShellBrowserError("safaridriver process group custody was lost") from None
    except OSError:
        raise WebShellBrowserError("safaridriver process group cleanup failed") from None
    return _wait_for_retained_process(process, deadline=deadline)
