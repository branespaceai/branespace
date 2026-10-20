"""Ordinary-user retirement probe; only the systemd bus is a fixture.

Native parent/UID checks, private/public registration, runtime custody and the
existing SQLite home are real. No live host service or user data is touched.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def exercise(resources, home, operation):
    import pwd

    from branespace.app.runtime.custody import updates
    from branespace.app.runtime.custody.registrations import SharedPackageRegistration
    from branespace.app.runtime.desktop import systemd
    from branespace.app.runtime.desktop.selection import ServicePaths, load

    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    paths = ServicePaths(home, user, "linux")
    captured = home / "retirement-fixture.json"
    if operation == "retirement-capture":
        (home / "kept-physical-file").write_bytes(b"ordinary owner file")
        databases = []
        for path in home.rglob("*"):
            if path.is_file():
                with path.open("rb") as stream:
                    if stream.read(16) == b"SQLite format 3\x00":
                        databases.append(path)
        assert databases
        files = [*databases, home / "kept-physical-file"]
        captured.write_text(
            json.dumps(
                {
                    str(path.relative_to(home)): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in files
                }
            )
        )
        return 0
    if operation == "retirement-reject-disable":
        (home / "reject-retirement").touch()
        return 0
    if operation == "retirement-drop-completion":
        (home / "drop-retirement-completion").touch()
        return 0
    if operation in {"retirement-verify", "retirement-check-data"}:
        for name, digest in json.loads(captured.read_text()).items():
            assert hashlib.sha256((home / name).read_bytes()).hexdigest() == digest
        if operation == "retirement-verify":
            assert not paths.selection.exists() and not paths.unit.exists()
            assert not paths.state.exists()
        return 0
    assert operation == "--package-owner-retirement"
    assert os.getuid() == os.geteuid() and os.getuid() in {10001, 65534}
    enabled = True

    def state(service):
        present = service.paths.unit.exists()
        return {
            "LoadState": "loaded" if present else "not-found",
            "FragmentPath": str(service.paths.unit) if present else "",
            "DropInPaths": "",
            "NeedDaemonReload": "no",
            "ActiveState": "inactive",
            "SubState": "dead",
            "MainPID": "0",
            "ControlGroup": "",
        }

    def command(service, action, *arguments):
        nonlocal enabled
        if action == "disable":
            shared = SharedPackageRegistration.for_selection(service.paths, load(service.paths))
            assert shared.phase() == "retiring"
            if (home / "reject-retirement").exists():
                return subprocess.CompletedProcess([], 1, stdout="")
            enabled = False
        elif action == "is-enabled":
            if not service.paths.unit.exists():
                return subprocess.CompletedProcess([], 4, stdout="not-found\n")
            return subprocess.CompletedProcess(
                [], 0 if enabled else 1, stdout="enabled\n" if enabled else "disabled\n"
            )
        elif action != "daemon-reload":
            raise AssertionError(f"Unexpected native retirement command: {action}")
        return subprocess.CompletedProcess([], 0, stdout="")

    from branespace.app.runtime.custody import direct_update

    reply = direct_update._owner_reply

    def owner_reply(stream, phase, digest):
        if phase == "completed" and (home / "drop-retirement-completion").exists():
            os._exit(9)  # Deliberate loss after private/native registration removal.
        return reply(stream, phase, digest)

    sys.argv = ["retirement-fixture", "--package-owner-retirement", str(resources)]
    with (
        patch.object(systemd.SystemdUserService, "_state", autospec=True, side_effect=state),
        patch.object(systemd.SystemdUserService, "command", autospec=True, side_effect=command),
        patch.object(direct_update, "_owner_reply", side_effect=owner_reply),
    ):
        return updates._package_owner_retirement_main()
