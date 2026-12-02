"""Exact installed release and home identity selected by the native operator."""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

from .files import DesktopServiceError, directory, json_bytes, read_bytes, read_json, write_bytes

SCHEMA = "branespace.desktop_service.v1"
_PATH_FIELDS = (
    "compatibility_record_path",
    "compatibility_lock_path",
    "shell_archive_path",
    "core_wheel_path",
    "integration_contract_path",
    "app_home",
)


def runtime_path(value: str) -> Path:
    """Keep saved runtime identity independent of a Win32 verbatim prefix.

    Do not resolve symlinks: a POSIX virtualenv must keep its own interpreter.
    Native application readers still verify file identity and reject reparses.
    """
    if sys.platform == "win32" and re.match(r"^\\\\\?\\[A-Za-z]:\\", value):
        value = value[4:]
    return Path(value).absolute()


def absolute(value: object) -> Path:
    if type(value) is not str or not value or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise DesktopServiceError("invalid_selection")
    path = Path(value)
    if not path.is_absolute() or path == path.parent or str(path) != os.path.normpath(value):
        raise DesktopServiceError("invalid_selection")
    return path


@dataclass(frozen=True)
class ServicePaths:
    home: Path
    user_home: Path
    platform: str = "darwin"
    local_state_home: Path | None = None

    @property
    def label(self) -> str:
        key = hashlib.sha256(str(self.home).encode()).hexdigest()[:24]
        return "ai.branespace.desktop." + key

    @property
    def directory(self) -> Path:
        if self.platform == "win32":
            if self.local_state_home is None:
                raise DesktopServiceError("desktop_user_required")
            return self.local_state_home / "branespace/desktop" / self.label
        if self.platform == "linux":
            return self.user_home / ".local/state/branespace/desktop" / self.label
        return self.user_home / "Library/Application Support/branespace/desktop" / self.label

    @property
    def selection(self) -> Path:
        return self.directory / "selection.json"

    @property
    def state(self) -> Path:
        return self.directory / "state.json"

    @property
    def update_only(self) -> Path:
        return self.directory / "update-only.json"

    @property
    def plist(self) -> Path:
        if self.platform != "darwin":
            raise DesktopServiceError("macos_user_required")
        return self.user_home / "Library/LaunchAgents" / (self.label + ".plist")

    @property
    def unit(self) -> Path:
        if self.platform != "linux":
            raise DesktopServiceError("linux_user_required")
        return self.user_home / ".config/systemd/user" / (self.label + ".service")

    def prepare(self, *, login: bool = True) -> None:
        if self.platform == "win32":
            directory(self.directory, private=True, create=True)
            return
        directory(self.user_home)
        parents = (
            (".local", ".local/state", ".local/state/branespace")
            if self.platform == "linux"
            else (
                "Library",
                "Library/Application Support",
                "Library/Application Support/branespace",
            )
        )
        for suffix in parents:
            directory(self.user_home / suffix, create=True)
        directory(self.directory.parent, private=True, create=True)
        directory(self.directory, private=True, create=True)
        if login:
            if self.platform == "linux":
                for suffix in (".config", ".config/systemd"):
                    directory(self.user_home / suffix, create=True)
            directory((self.unit if self.platform == "linux" else self.plist).parent, create=True)


def paths_for(home: Path, *, macos_only: bool = False) -> ServicePaths:
    if macos_only and sys.platform != "darwin":
        raise DesktopServiceError("macos_user_required")
    if sys.platform == "win32":
        from .windows import user_paths

        user, local = user_paths()
        return ServicePaths(absolute(str(home)), user, "win32", local)
    if sys.platform not in {"darwin", "linux"} or os.getuid() == 0:
        raise DesktopServiceError("desktop_user_required")
    user_home = Path.home().resolve()
    if sys.platform == "linux" and (
        os.environ.get("XDG_CONFIG_HOME") or str(user_home / ".config")
    ) != str(user_home / ".config"):
        raise DesktopServiceError("service_config_home_unsupported")
    return ServicePaths(absolute(str(home)), user_home, sys.platform)


@dataclass(frozen=True)
class DesktopSelection:
    spec: WebShellLaunchSpec
    installation_id: str
    interpreter: Path

    def payload(self) -> dict[str, object]:
        return {
            "schema": SCHEMA,
            "installation_id": self.installation_id,
            "interpreter": str(self.interpreter),
            "release": {
                **{key: str(getattr(self.spec, key)) for key in _PATH_FIELDS},
                "expected_compatibility_record_sha256": self.spec.expected_compatibility_record_sha256,
                "plugin_source_roots": [str(root) for root in self.spec.plugin_source_roots],
            },
        }

    def require_home(self) -> None:
        metadata = load_installed_runtime_metadata(self.spec.app_home)
        if metadata is None or not metadata.initial_pairing_issued:
            raise DesktopServiceError("interactive_setup_required")
        if metadata.installation_id != self.installation_id:
            raise DesktopServiceError("installation_changed")

    def require_runtime(self) -> None:
        self.require_home()
        # Keep the virtualenv path: resolving a Python symlink would select its
        # base interpreter and lose the installed environment.
        if self.interpreter != runtime_path(sys.executable):
            raise DesktopServiceError("interpreter_changed")

    def verify_release(self) -> None:
        self.require_runtime()
        verify_web_shell_release(
            **{
                key: getattr(self.spec, key)
                for key in (*_PATH_FIELDS[:-1], "expected_compatibility_record_sha256")
            }
        )


def select(spec: WebShellLaunchSpec) -> DesktopSelection:
    if spec.rebind_origin or spec.storage_setup:
        raise DesktopServiceError("interactive_setup_required")
    metadata = load_installed_runtime_metadata(spec.app_home)
    if metadata is None or not metadata.initial_pairing_issued:
        raise DesktopServiceError("interactive_setup_required")
    selection = DesktopSelection(spec, metadata.installation_id, runtime_path(sys.executable))
    # Roundtrip through the same closed parser used on automatic startup.
    selection = parse(selection.payload())
    selection.verify_release()
    return selection


def parse(payload: dict[str, object]) -> DesktopSelection:
    if (
        set(payload) != {"schema", "installation_id", "interpreter", "release"}
        or payload["schema"] != SCHEMA
    ):
        raise DesktopServiceError("invalid_selection")
    release = payload["release"]
    if type(release) is not dict or set(release) != {
        *_PATH_FIELDS,
        "expected_compatibility_record_sha256",
        "plugin_source_roots",
    }:
        raise DesktopServiceError("invalid_selection")
    digest = release["expected_compatibility_record_sha256"]
    if type(digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise DesktopServiceError("invalid_selection")
    roots = release["plugin_source_roots"]
    if type(roots) is not list or len(roots) > 32:
        raise DesktopServiceError("invalid_selection")
    identity = payload["installation_id"]
    if type(identity) is not str or not re.fullmatch(
        r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", identity
    ):
        raise DesktopServiceError("invalid_selection")
    return DesktopSelection(
        WebShellLaunchSpec(
            **{key: absolute(release[key]) for key in _PATH_FIELDS},
            expected_compatibility_record_sha256=digest,
            plugin_source_roots=tuple(absolute(root) for root in roots),
        ),
        identity,
        absolute(payload["interpreter"]),
    )


def load(paths: ServicePaths) -> DesktopSelection:
    result = parse(read_json(paths.selection))
    if result.spec.app_home != paths.home:
        raise DesktopServiceError("installation_changed")
    return result


def save(paths: ServicePaths, selection: DesktopSelection) -> None:
    write_bytes(paths.selection, json_bytes(selection.payload()))


def workspace_definition(paths: ServicePaths, selection: DesktopSelection) -> bytes:
    """Private choice to participate in updates without an OS login job."""
    return json_bytes(
        {
            "schema": "branespace.desktop_update_workspace.v1",
            "registration_id": paths.label,
            "installation_id": selection.installation_id,
        }
    )


def update_only(paths: ServicePaths, selection: DesktopSelection) -> bool:
    try:
        raw = read_bytes(paths.update_only)
    except FileNotFoundError:
        return False  # Existing selections are login registrations.
    if raw != workspace_definition(paths, selection):
        raise DesktopServiceError("registration_changed")
    return True


def require_no_login_definition(paths: ServicePaths, selection: DesktopSelection) -> None:
    if paths.platform == "win32":
        from .windows import WindowsUserTask

        WindowsUserTask(paths).require_absent(selection)
        return
    expected = (
        (paths.plist,)
        if paths.platform != "linux"
        else (
            paths.unit,
            paths.unit.parent / "default.target.wants" / paths.unit.name,
        )
    )
    for path in expected:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise DesktopServiceError("registration_changed")
    if paths.platform == "linux":
        from .systemd import SystemdUserService

        SystemdUserService(paths).require_absent()
    else:
        from .launchd import LaunchAgent

        if LaunchAgent(paths).registered():
            raise DesktopServiceError("registration_changed")
