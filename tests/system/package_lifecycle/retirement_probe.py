"""Ordinary-user retirement probe with a substituted native service manager.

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
    from branespace.app.runtime.desktop import launchd, systemd
    from branespace.app.runtime.desktop.files import DesktopServiceError
    from branespace.app.runtime.desktop.selection import ServicePaths, load

    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    paths = ServicePaths(home, user, sys.platform)
    definition = paths.plist if sys.platform == "darwin" else paths.unit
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
    if operation == "retirement-allow-disable":
        (home / "reject-retirement").unlink()
        return 0
    if operation == "retirement-reject-reload":
        (home / "reject-retirement-reload").touch()
        return 0
    if operation == "retirement-allow-reload":
        (home / "reject-retirement-reload").unlink()
        return 0
    if operation == "retirement-drop-completion":
        (home / "drop-retirement-completion").touch()
        return 0
    if operation in {"retirement-verify", "retirement-check-data"}:
        for name, digest in json.loads(captured.read_text()).items():
            assert hashlib.sha256((home / name).read_bytes()).hexdigest() == digest
        if operation == "retirement-verify":
            assert not paths.selection.exists() and not definition.exists()
            assert not paths.state.exists()
        return 0
    assert operation in {"--package-owner-retirement", "retirement-finish"}
    assert os.getuid() == os.geteuid() != 0
    if sys.platform == "linux":
        assert os.getuid() in {10001, 65534}
    enabled = True
    registered = True

    def launchd_command(service, action, target, **_kwargs):
        nonlocal registered
        if action == "print" and target == service.domain:
            return 0
        if action == "print" and target == service.target:
            return 0 if registered else 113
        if action == "bootout" and target == service.target:
            if (home / "reject-retirement").exists():
                raise DesktopServiceError("service_stop_unverified")
            registered = False
            return 0
        raise AssertionError("Unexpected native launchd fixture command")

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
        elif action == "daemon-reload" and (home / "reject-retirement-reload").exists():
            assert not service.paths.unit.exists()
            return subprocess.CompletedProcess([], 1, stdout="")
        elif action != "daemon-reload" and not (
            action == "stop" and operation == "retirement-finish"
        ):
            raise AssertionError(f"Unexpected native retirement command: {action}")
        return subprocess.CompletedProcess([], 0, stdout="")

    from branespace.app.runtime.custody import direct_update

    reply = direct_update._owner_reply

    def owner_reply(stream, phase, digest):
        if phase == "completed" and (home / "drop-retirement-completion").exists():
            os._exit(9)  # Deliberate loss after private/native registration removal.
        return reply(stream, phase, digest)

    application_root = resources.parent.parent if sys.platform == "darwin" else resources
    sys.argv = ["retirement-fixture", "--package-owner-retirement", str(application_root)]
    with (
        patch.object(systemd.SystemdUserService, "_state", autospec=True, side_effect=state),
        patch.object(systemd.SystemdUserService, "command", autospec=True, side_effect=command),
        patch.object(launchd.LaunchAgent, "command", autospec=True, side_effect=launchd_command),
        patch.object(direct_update, "_owner_reply", side_effect=owner_reply),
    ):
        if operation == "retirement-finish":
            import io
            from contextlib import redirect_stdout
            from types import SimpleNamespace

            from branespace.app.cli.commands.desktop.application import run_app_command
            from branespace.app.runtime.desktop import application
            from branespace.app.runtime.desktop.selection import DesktopSelection

            selected = load(paths)
            output = io.StringIO()
            # The same portable-runtime substitution as the owning fixture;
            # registration, native helper, CLI action and private state are real.
            with (
                patch.object(DesktopSelection, "require_runtime"),
                patch.object(application, "app_spec", return_value=selected.spec),
                redirect_stdout(output),
            ):
                before = application.observation(paths, selected.spec)
                assert before["reason"] == "package_registration_retiring"
                assert (
                    run_app_command(
                        SimpleNamespace(action="disable", resources=resources, home=home)
                    )
                    == 0
                ), output.getvalue()
            after = json.loads(output.getvalue())
            assert after["state"] == "prepared" and not after["background_registered"], after
            return 0
        return updates._package_owner_retirement_main()
