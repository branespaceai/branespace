"""Bounded interpreter authentication and direct-gate process custody."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import (
    run_captured_process_text,
    run_process_with_logged_output,
)
from tools.release_foundation.python_environment import (
    QUALIFIED_PIP_VERSION,
    LockedWheel,
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
    validate_locked_pth_policy,
    validate_locked_wheelhouse_current,
    validate_site_packages_inventory,
)
from tools.release_foundation.trusted_tools import sanitized_release_environment

MAX_CAPTURE_BYTES = 1024 * 1024
AUTHENTICATION_TIMEOUT_SECONDS = 30
MAX_PYVENV_CONFIG_BYTES = 16 * 1024
MAX_GATE_STDOUT_BYTES = 8 * 1024 * 1024
MAX_GATE_STDERR_BYTES = 8 * 1024 * 1024
GATE_HEARTBEAT_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class DiagnosticDirectory:
    """Descriptor-retained private root for noncanonical gate diagnostics."""

    root: Path
    descriptor: int

    def require_current(self) -> None:
        require_private_directory_current(
            self.root, self.descriptor, label="release diagnostic directory"
        )


@dataclass(frozen=True, slots=True)
class _LauncherSnapshot:
    launcher: Path
    launcher_status: tuple[int, ...]
    target_status: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _EnvironmentSnapshot:
    launcher: _LauncherSnapshot
    prefix: Path
    base_prefix: Path
    site_packages: Path
    pyvenv_config: bytes


@contextmanager
def private_gate_home() -> Path:
    """Provide a private, disposable HOME so gates cannot use operator state."""

    root = Path(tempfile.mkdtemp(prefix="branespace-direct-gate-home-")).resolve()
    os.chmod(root, 0o700)
    for relative in (".cache", ".config", ".local", ".local/share", "tmp"):
        root.joinpath(relative).mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        yield root
    finally:
        _remove_private_home(root)


def open_private_directory(path: Path, *, label: str) -> tuple[Path, int]:
    expanded = path.expanduser()
    try:
        before = expanded.lstat()
        resolved = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or resolved != expanded.absolute()
        or before.st_uid != os.getuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise ReleaseValidationError(f"{label} must be canonical and private")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(resolved, flags)
        after = os.fstat(descriptor)
    except OSError as exc:
        if descriptor >= 0:
            os.close(descriptor)
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if (
        (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        or not stat.S_ISDIR(after.st_mode)
        or after.st_uid != os.getuid()
        or stat.S_IMODE(after.st_mode) != 0o700
    ):
        os.close(descriptor)
        raise ReleaseValidationError(f"{label} changed while opening")
    return resolved, descriptor


def require_private_directory_current(root: Path, directory_descriptor: int, *, label: str) -> None:
    try:
        named = root.lstat()
        opened = os.fstat(directory_descriptor)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} changed") from exc
    if (
        (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino)
        or not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.getuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise ReleaseValidationError(f"{label} changed")


@contextmanager
def private_diagnostic_directory(path: Path) -> Iterator[DiagnosticDirectory]:
    """Open one canonical current-user 0700 diagnostic directory by descriptor."""

    resolved, descriptor = open_private_directory(path, label="release diagnostic directory")
    diagnostics = DiagnosticDirectory(resolved, descriptor)
    try:
        yield diagnostics
    finally:
        os.close(descriptor)


def sanitized_environment(home: Path) -> dict[str, str]:
    environment = sanitized_release_environment()
    environment.update(
        {
            "HOME": str(home),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONNOUSERSITE": "1",
            "RUFF_NO_CACHE": "1",
            "TMPDIR": str(home / "tmp"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
        }
    )
    return environment


def authenticate_python(
    path: Path,
    *,
    lock: Mapping[str, object],
    environment: Mapping[str, str],
    require_current_runtime: bool,
    expected_distributions: Mapping[str, str],
    dependency_wheelhouse: Path,
    dependency_lock_bytes: bytes,
    locked_wheelhouse: LockedWheelhouseSnapshot | None = None,
) -> Path:
    """Authenticate a launcher as the exact qualified CPython/dev environment."""

    host = _required_mapping(lock, "qualified_host")
    before = _environment_snapshot(
        path,
        host=host,
        require_current_runtime=require_current_runtime,
    )
    expected = dict(expected_distributions)
    pip_version = host.get("pip_version")
    if pip_version != QUALIFIED_PIP_VERSION or "pip" in expected:
        raise ReleaseValidationError("qualified pip identity is invalid")
    expected["pip"] = QUALIFIED_PIP_VERSION
    if locked_wheelhouse is None:
        wheels = inspect_locked_wheelhouse(
            dependency_wheelhouse,
            dependency_lock_bytes,
            include_bundled_pip=True,
        )
    else:
        wheels = locked_wheelhouse
        if wheels.root != dependency_wheelhouse.expanduser().absolute():
            raise ReleaseValidationError("dependency wheelhouse snapshot path is not exact")
        validate_locked_wheelhouse_current(wheels)
    installed_wheels = _installed_dev_wheels(wheels)
    _validate_site_packages(before.site_packages, expected=expected, wheels=installed_wheels)
    probe = (
        "import json,sys;"
        "print(json.dumps({'implementation':sys.implementation.name,"
        "'version':'.'.join(map(str,sys.version_info[:3])),"
        "'executable':sys.executable,'prefix':sys.prefix,"
        "'base_prefix':sys.base_prefix,"
        "'flags':[sys.flags.isolated,sys.flags.no_site,"
        "sys.flags.no_user_site,sys.flags.dont_write_bytecode]},"
        "sort_keys=True,separators=(',',':')))"
    )
    raw = run_captured_process(
        (str(before.launcher.launcher), "-I", "-B", "-c", probe),
        cwd=before.launcher.launcher.parent,
        environment=environment,
        timeout_seconds=AUTHENTICATION_TIMEOUT_SECONDS,
        label="Python authentication",
    )
    try:
        value = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseValidationError("Python authentication response is invalid") from exc
    if type(value) is not dict:
        raise ReleaseValidationError("Python authentication response is invalid")
    expected_version = host.get("python_version")
    expected_implementation = str(host.get("python_implementation", "")).lower()
    if (
        value.get("implementation") != expected_implementation
        or value.get("version") != expected_version
        or value.get("executable") != str(before.launcher.launcher)
        or value.get("prefix") != str(before.prefix)
        or value.get("base_prefix") != str(before.base_prefix)
        or value.get("flags") != [1, 0, 1, 1]
    ):
        raise ReleaseValidationError("Python launcher is not the qualified release environment")
    after = _environment_snapshot(
        path,
        host=host,
        require_current_runtime=require_current_runtime,
    )
    if after != before:
        raise ReleaseValidationError("Python environment changed during authentication")
    validate_locked_wheelhouse_current(wheels)
    _validate_site_packages(after.site_packages, expected=expected, wheels=installed_wheels)
    return before.launcher.launcher


def run_gate_process(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: int,
    gate_id: str,
    diagnostics: DiagnosticDirectory,
) -> None:
    """Run one exact argv with bounded private diagnostics and safe progress."""

    label = f"direct gate {gate_id}"
    with _gate_diagnostic_log(diagnostics, gate_id=gate_id) as (path, descriptor):
        print(f"release gate {gate_id} private diagnostics: {path}", file=sys.stderr, flush=True)
        _write_diagnostic_marker(
            descriptor,
            f"branespace-release-gate-v1 gate={gate_id} state=started "
            f"timeout_seconds={timeout_seconds}\n",
            label=label,
        )

        def heartbeat(
            elapsed: float,
            stdout_bytes: int,
            stderr_bytes: int,
            last_output_age: float,
        ) -> None:
            print(
                "branespace release gate heartbeat: "
                f"gate={gate_id} elapsed_seconds={int(elapsed)} "
                f"stdout_bytes={stdout_bytes} stderr_bytes={stderr_bytes} "
                f"last_output_age_seconds={int(last_output_age)}",
                file=sys.stderr,
                flush=True,
            )

        try:
            completed = run_process_with_logged_output(
                arguments,
                cwd=cwd,
                environment=environment,
                timeout_seconds=timeout_seconds,
                label=label,
                log_descriptor=descriptor,
                maximum_stdout_bytes=MAX_GATE_STDOUT_BYTES,
                maximum_stderr_bytes=MAX_GATE_STDERR_BYTES,
                heartbeat_seconds=GATE_HEARTBEAT_SECONDS,
                heartbeat=heartbeat,
            )
        except BaseException as exc:
            classification = _diagnostic_failure_classification(exc, label=label)
            with suppress(ReleaseValidationError):
                _write_diagnostic_marker(
                    descriptor,
                    "branespace-release-gate-v1 "
                    f"gate={gate_id} state=failed classification={classification}\n",
                    label=label,
                )
                os.fsync(descriptor)
            if isinstance(exc, ReleaseValidationError) and str(exc) == f"{label} timed out":
                raise ReleaseValidationError(
                    f"direct gate {gate_id} exceeded its pinned timeout"
                ) from exc
            raise
        if completed.returncode != 0:
            _write_diagnostic_marker(
                descriptor,
                "branespace-release-gate-v1 "
                f"gate={gate_id} state=failed classification=nonzero "
                f"returncode={completed.returncode}\n",
                label=label,
            )
            os.fsync(descriptor)
            raise ReleaseValidationError(f"direct gate {gate_id} failed")
        _write_diagnostic_marker(
            descriptor,
            "branespace-release-gate-v1 "
            f"gate={gate_id} state=passed returncode=0 "
            f"stdout_bytes={completed.stdout_bytes} "
            f"stderr_bytes={completed.stderr_bytes}\n",
            label=label,
        )
        os.fsync(descriptor)


@contextmanager
def _gate_diagnostic_log(
    diagnostics: DiagnosticDirectory,
    *,
    gate_id: str,
) -> Iterator[tuple[Path, int]]:
    diagnostics.require_current()
    name = f"{gate_id}.log"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=diagnostics.descriptor)
        os.fchmod(descriptor, 0o600)
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_uid != os.getuid()
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
        ):
            raise ReleaseValidationError("release diagnostic log is unsafe")
        identity = (status.st_dev, status.st_ino)
        os.fsync(diagnostics.descriptor)
        try:
            yield diagnostics.root / name, descriptor
        finally:
            os.fsync(descriptor)
            diagnostics.require_current()
            named = os.stat(name, dir_fd=diagnostics.descriptor, follow_symlinks=False)
            current = os.fstat(descriptor)
            if (
                (named.st_dev, named.st_ino) != identity
                or (current.st_dev, current.st_ino) != identity
                or not stat.S_ISREG(named.st_mode)
                or named.st_uid != os.getuid()
                or stat.S_IMODE(named.st_mode) != 0o600
                or named.st_nlink != 1
            ):
                raise ReleaseValidationError("release diagnostic log changed")
    except OSError as exc:
        raise ReleaseValidationError("release diagnostic log is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _write_diagnostic_marker(descriptor: int, marker: str, *, label: str) -> None:
    remaining = memoryview(marker.encode("ascii"))
    try:
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("short diagnostic write")
            remaining = remaining[written:]
    except OSError as exc:
        raise ReleaseValidationError(f"{label} diagnostic output failed") from exc


def _diagnostic_failure_classification(exc: BaseException, *, label: str) -> str:
    if not isinstance(exc, ReleaseValidationError):
        return "interrupted"
    message = str(exc)
    if message == f"{label} timed out":
        return "timeout"
    if message == f"{label} process acquisition outcome is unknown":
        return "outcome_unknown"
    if message.endswith(" exceeded its bound"):
        return "output_limit"
    if message.endswith(" left a descendant process") or "process group" in message:
        return "custody"
    if message.endswith(" diagnostic output failed"):
        return "diagnostic_failure"
    return "runner"


def run_captured_process(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: int,
    label: str,
    child_umask: int | None = None,
) -> str:
    """Run a bounded inspection command without exposing its output in errors."""

    try:
        return run_captured_process_text(
            arguments,
            cwd=cwd,
            environment=environment,
            timeout_seconds=timeout_seconds,
            label=label,
            maximum_bytes=MAX_CAPTURE_BYTES,
            child_umask=child_umask,
        )
    except OSError as exc:
        raise ReleaseValidationError(f"{label} failed") from exc


def _launcher_snapshot(path: Path) -> _LauncherSnapshot:
    launcher = path.expanduser().absolute()
    try:
        launcher_status = launcher.lstat()
        target = launcher.resolve(strict=True)
        target_status = target.stat()
    except OSError as exc:
        raise ReleaseValidationError("Python launcher is unavailable") from exc
    if (
        not (stat.S_ISREG(launcher_status.st_mode) or stat.S_ISLNK(launcher_status.st_mode))
        or not stat.S_ISREG(target_status.st_mode)
        or not os.access(launcher, os.X_OK)
    ):
        raise ReleaseValidationError("Python launcher is not an executable file")
    return _LauncherSnapshot(
        launcher,
        _status_snapshot(launcher_status),
        _status_snapshot(target_status),
    )


def _environment_snapshot(
    path: Path,
    *,
    host: Mapping[str, object],
    require_current_runtime: bool,
) -> _EnvironmentSnapshot:
    if require_current_runtime is not True:
        raise ReleaseValidationError("direct gates require the current release Python")
    launcher = _launcher_snapshot(path)
    current_launcher = Path(sys.executable).expanduser().absolute()
    if launcher.launcher != current_launcher:
        raise ReleaseValidationError("Python launcher is not the release authority interpreter")

    prefix = launcher.launcher.parent.parent
    base_prefix = Path(sys.base_prefix).expanduser().absolute()
    current_prefix = Path(sys.prefix).expanduser().absolute()
    if current_prefix != prefix:
        raise ReleaseValidationError("Python launcher is not inside its active environment")
    _require_canonical_owned_directory(prefix, label="Python environment")
    _require_canonical_owned_directory(launcher.launcher.parent, label="Python bin directory")
    _require_canonical_system_directory(base_prefix, label="base Python environment")

    version = host.get("python_version")
    if type(version) is not str or not version:
        raise ReleaseValidationError("qualified Python version is invalid")
    major_minor = ".".join(version.split(".")[:2])
    if major_minor != f"{sys.version_info.major}.{sys.version_info.minor}":
        raise ReleaseValidationError("qualified Python version is invalid")
    site_packages = prefix / "lib" / f"python{major_minor}" / "site-packages"
    for directory, label in (
        (prefix / "lib", "Python library directory"),
        (site_packages.parent, "Python version directory"),
        (site_packages, "Python site-packages"),
    ):
        _require_canonical_owned_directory(directory, label=label)

    config_path = prefix / "pyvenv.cfg"
    config_bytes = _read_stable_private_file(
        config_path,
        maximum=MAX_PYVENV_CONFIG_BYTES,
        label="pyvenv.cfg",
    )
    config = _parse_pyvenv_config(config_bytes)
    base_executable = Path(getattr(sys, "_base_executable", "")).expanduser().absolute()
    try:
        resolved_base_executable = base_executable.resolve(strict=True)
        resolved_config_executable = Path(config["executable"]).resolve(strict=True)
        resolved_home = Path(config["home"]).resolve(strict=True)
        resolved_launcher_target = launcher.launcher.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("pyvenv.cfg contains an unavailable path") from exc
    if (
        config["version"] != version
        or config["include-system-site-packages"] != "false"
        or resolved_config_executable != resolved_base_executable
        or resolved_launcher_target != resolved_base_executable
        or resolved_home != resolved_base_executable.parent
        or base_prefix.resolve(strict=True) != resolved_base_executable.parent.parent
    ):
        raise ReleaseValidationError("Python environment does not match pyvenv.cfg")
    _validate_venv_command(
        config["command"],
        prefix=prefix,
        base_executable=resolved_base_executable,
    )
    return _EnvironmentSnapshot(
        launcher=launcher,
        prefix=prefix,
        base_prefix=base_prefix,
        site_packages=site_packages,
        pyvenv_config=config_bytes,
    )


def _parse_pyvenv_config(contents: bytes) -> dict[str, str]:
    try:
        text = contents.decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("pyvenv.cfg is not UTF-8") from exc
    if not text.endswith("\n") or "\r" in text or "\x00" in text:
        raise ReleaseValidationError("pyvenv.cfg framing is invalid")
    expected = {
        "home",
        "include-system-site-packages",
        "version",
        "executable",
        "command",
    }
    result: dict[str, str] = {}
    for line in text.removesuffix("\n").split("\n"):
        key, separator, value = line.partition(" = ")
        if not separator or key not in expected or not value or key in result:
            raise ReleaseValidationError("pyvenv.cfg is invalid")
        result[key] = value
    if set(result) != expected:
        raise ReleaseValidationError("pyvenv.cfg is incomplete")
    return result


def _validate_venv_command(
    value: str,
    *,
    prefix: Path,
    base_executable: Path,
) -> None:
    try:
        arguments = shlex.split(value, posix=True)
    except ValueError as exc:
        raise ReleaseValidationError("pyvenv.cfg creation command is invalid") from exc
    # Python records the exact venv invocation in this field.  Any additional
    # option is an intentional compatibility change, not ambient authority.
    if (
        len(arguments) != 5
        or arguments[1:4] != ["-m", "venv", "--without-pip"]
        or arguments[4] != str(prefix)
    ):
        raise ReleaseValidationError("Python environment was not created without pip")
    try:
        command_python = Path(arguments[0]).resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("pyvenv.cfg creation interpreter is unavailable") from exc
    if command_python != base_executable:
        raise ReleaseValidationError("pyvenv.cfg creation interpreter is not qualified")


def _validate_site_packages(
    site_packages: Path,
    *,
    expected: Mapping[str, str],
    wheels: Mapping[str, LockedWheel],
) -> None:
    allowed_locked_pth = validate_locked_pth_policy(
        expected_packages=expected,
        locked_wheels=wheels,
    )
    validate_site_packages_inventory(
        site_packages,
        expected_packages=expected,
        locked_wheels=wheels,
        allowed_locked_pth=allowed_locked_pth,
    )


def _installed_dev_wheels(
    snapshot: LockedWheelhouseSnapshot,
) -> Mapping[str, LockedWheel]:
    return {
        name: LockedWheel(
            filename=wheel.filename,
            version=wheel.version,
            sha256=wheel.sha256,
            contents=wheel.contents,
            source_url=None,
        )
        for name, wheel in snapshot.items()
    }


def _read_stable_private_file(path: Path, *, maximum: int, label: str) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        before_name = path.lstat()
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    try:
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) & 0o022
            or before.st_size <= 0
            or before.st_size > maximum
            or _status_snapshot(before_name) != _status_snapshot(before)
        ):
            raise ReleaseValidationError(f"{label} has an unsafe filesystem identity")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                raise ReleaseValidationError(f"{label} changed while being read")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ReleaseValidationError(f"{label} changed while being read")
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    try:
        after_name = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} changed while being read") from exc
    if _status_snapshot(after) != _status_snapshot(before) or _status_snapshot(
        after_name
    ) != _status_snapshot(before):
        raise ReleaseValidationError(f"{label} changed while being read")
    return b"".join(chunks)


def _require_canonical_owned_directory(path: Path, *, label: str) -> None:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if (
        resolved != path
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) & 0o022
    ):
        raise ReleaseValidationError(f"{label} has an unsafe filesystem identity")


def _require_canonical_system_directory(path: Path, *, label: str) -> None:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} is unavailable") from exc
    if (
        resolved != path
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != 0
        or stat.S_IMODE(status.st_mode) & 0o002
    ):
        raise ReleaseValidationError(f"{label} has an unsafe filesystem identity")


def _remove_private_home(root: Path) -> None:
    for directory, names, filenames in os.walk(root, topdown=False, followlinks=False):
        directory_path = Path(directory)
        for name in filenames:
            with suppress(OSError):
                os.chmod(directory_path / name, 0o600, follow_symlinks=False)
        for name in names:
            with suppress(OSError):
                os.chmod(directory_path / name, 0o700, follow_symlinks=False)
        with suppress(OSError):
            os.chmod(directory_path, 0o700)
    try:
        shutil.rmtree(root)
    except OSError as exc:
        raise ReleaseValidationError("private direct-gate HOME cleanup failed") from exc


def _required_mapping(values: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = values.get(key)
    if not isinstance(value, Mapping):
        raise ReleaseValidationError(f"qualified host {key} is invalid")
    return value


def _status_snapshot(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_gid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
        getattr(value, "st_flags", 0),
    )


__all__ = [
    "DiagnosticDirectory",
    "authenticate_python",
    "private_diagnostic_directory",
    "private_gate_home",
    "run_captured_process",
    "run_gate_process",
    "sanitized_environment",
]
