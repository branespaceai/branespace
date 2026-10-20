"""Private same-PID continuation from the verified replacement native launcher.

The native entry has checked application completion and retained its image lease.
This entry verifies the exact private registration/database before consuming the
inherited listeners. Only a ready supervisor retires the registration hold. No
pairing, acquisition, storage maintenance, update retry or effect replay occurs.
"""

from __future__ import annotations

import hashlib
import json
import os
import select
import signal
import stat
import sys
from contextlib import suppress
from pathlib import Path
from uuid import UUID

from branespace.app.runtime.desktop import launchd, runner, systemd
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.selection import load, paths_for
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance

from .adoption import InheritedServiceCustody
from .application import application_child
from .registration_update import _FILENAME, _read, _sha256
from .registrations import SharedPackageRegistration

_ROLES = ("directory_fd", "runtime_fd", "storage_fd", "control_fd", "core_fd", "shell_fd")


def _object(items):
    value = {}
    for name, item in items:
        if name in value:
            raise DesktopServiceError("invalid_update_registration")
        value[name] = item
    return value


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _decode(raw):
    import fcntl

    value = json.loads(raw, object_pairs_hook=_object)
    if (
        sys.platform not in {"darwin", "linux"}
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
        or type(value) is not dict
        or _canonical(value) != raw
        or set(value)
        != set(_ROLES)
        | {
            "schema",
            "completion_fd",
            "home",
            "generation_id",
            "update_id",
            "selection_digest",
            "application_intent",
        }
        or value["schema"] != "branespace.native_service_resume.v1"
        or any(type(value[key]) is not int or value[key] < 3 for key in (*_ROLES, "completion_fd"))
        or len({value[key] for key in (*_ROLES, "completion_fd")}) != 7
        or any(str(UUID(value[key])) != value[key] for key in ("generation_id", "update_id"))
    ):
        raise DesktopServiceError("invalid_update_registration")
    intent = value["application_intent"]
    if (
        type(intent) is not dict
        or set(intent)
        != {
            "schema",
            "application",
            "owner",
            "update_id",
            "previous_sha256",
            "candidate_sha256",
            "registrations_sha256",
        }
        or intent["schema"] != "branespace.application_update_intent.v1"
        or intent["update_id"] != value["update_id"]
        or hashlib.sha256(_canonical(intent)).hexdigest() != value["selection_digest"]
    ):
        raise DesktopServiceError("invalid_update_registration")
    home = Path(value["home"])
    if not home.is_absolute() or home.resolve(strict=True) != home:
        raise DesktopServiceError("unsafe_service_path")
    handles = tuple(value[key] for key in _ROLES)
    completion = value["completion_fd"]
    if (
        not stat.S_ISFIFO(os.fstat(completion).st_mode)
        or fcntl.fcntl(completion, fcntl.F_GETFL) & os.O_ACCMODE != os.O_WRONLY
    ):
        raise DesktopServiceError("invalid_update_registration")
    leases = application_child({})["pass_fds"]
    application = Path(intent["application"])
    if len(leases) != 1 or leases[0] in (*handles, completion):
        raise DesktopServiceError("invalid_app_bundle")
    actual = (
        os.readlink(f"/proc/self/fd/{leases[0]}")
        if sys.platform == "linux"
        else os.fsdecode(fcntl.fcntl(leases[0], fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
    )
    relative = "bin/branespace" if sys.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    if actual != str(application / relative):
        raise DesktopServiceError("invalid_app_bundle")
    for descriptor in (*handles, completion):
        os.set_inheritable(descriptor, False)
    return value, home, handles, completion


def _selected(paths, value):
    from branespace.app.runtime.desktop.management import manager

    selection = load(paths)
    current = _read(paths)
    platform = systemd if paths.platform == "linux" else launchd
    relative = "bin/branespace" if paths.platform == "linux" else "Contents/MacOS/BranespaceCLI"
    if (
        current is None
        or current["phase"] != "selected"
        or not current["was_running"]
        or current["update_id"] != value["update_id"]
        or current["installation_id"] != selection.installation_id
        or current["after_sha256"] != _sha256(json_bytes(selection.payload()))
        or current["storage_after_sha256"]
        != _sha256(capture_settled_binding(paths.home).to_bytes())
        or platform._native_launcher(selection)
        != Path(value["application_intent"]["application"]) / relative
    ):
        raise DesktopServiceError("update_registration_changed")
    selection.require_runtime()
    manager(paths).require_definition(selection)
    shared = SharedPackageRegistration.for_selection(paths, selection)
    package = value["application_intent"]["owner"] in {"homebrew", "apt", "dnf"}
    if (shared is not None) != package:
        raise DesktopServiceError("update_registration_changed")
    if shared is not None:
        shared.require_active()
    return selection, current


def _ready(paths, value, selection, evidence, completion):
    # This runs only after the supervisor's release, Core and Shell ready checks.
    # Lost acknowledgement is not permission to restart again: the completed
    # private record remains available for the owning updater's reconciliation.
    if _selected(paths, value) != (selection, evidence):
        raise DesktopServiceError("update_registration_changed")
    write_bytes(
        paths.directory / _FILENAME,
        json_bytes({**evidence, "phase": "completed"}),
        replace=True,
    )
    if _read(paths) != {**evidence, "phase": "completed"}:
        raise DesktopServiceError("update_registration_changed")
    # The controller may have exited. Once durable completion is confirmed,
    # losing its observation pipe must not stop the restored background service.
    with suppress(BrokenPipeError):
        os.write(completion, b"\x02")


def resume(raw: bytes) -> int:
    value, home, handles, completion = _decode(raw)
    custody = InheritedServiceCustody(home, handles)
    previous = signal.signal(signal.SIGTERM, runner._terminate)
    try:
        paths = paths_for(home)
        with locked(paths.directory / "runner.lock"):
            with borrow_native_storage_maintenance(
                home, directory=handles[0], descriptor=handles[2]
            ):
                selection, evidence = _selected(paths, value)
                if (
                    _sha256(select_core_storage(home).binding.to_bytes())
                    != evidence["storage_after_sha256"]
                ):
                    raise DesktopServiceError("storage_selection_changed")
            return runner._run_owned(
                paths,
                native_custody=custody,
                expected_selection=selection,
                on_running=lambda: _ready(paths, value, selection, evidence, completion),
            )
    finally:
        custody.close()
        os.close(completion)
        signal.signal(signal.SIGTERM, previous)


def main() -> int:
    try:
        if len(sys.argv) != 3:
            return 0
        descriptor, length = map(int, sys.argv[1:])
        if descriptor < 3 or not 0 < length <= 4096:
            return 0
        import fcntl

        if (
            not stat.S_ISFIFO(os.fstat(descriptor).st_mode)
            or fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY
            or not select.select([descriptor], [], [], 2)[0]
        ):
            return 0
        raw = os.read(descriptor, length + 1)
        os.close(descriptor)
        if len(raw) != length:
            return 0
        return resume(raw)
    except Exception, KeyboardInterrupt:
        # Known failure exits quietly. Pending registration still prevents an
        # OS-manager retry from clearing the update or issuing initial pairing.
        return 0


if __name__ == "__main__":
    from branespace.app.runtime.desktop.tls import configure_bundled_tls

    configure_bundled_tls()
    raise SystemExit(main())
