"""Unelevated workflow probe: real native inventory/files, a simulated systemd bus.

No bundled release or Core is started. Only source/release admission and systemd
responses are supplied by the fixture; registration custody and file writes are
the production implementations. A full systemd/package-manager rehearsal is separate.
"""

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.desktop import application as desktop
from branespace.app.runtime.desktop import management, runner, systemd
from branespace.app.runtime.desktop.files import DesktopServiceError, read_bytes
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec


def exercise(application: Path, user: Path, scenario: str) -> dict:
    home = user / "instance"
    home.mkdir(mode=0o700)
    sentinel = home / "keep-physical-file"
    sentinel.write_bytes(b"retained instance payload")
    paths = ServicePaths(home, user, "linux")
    paths.prepare()
    selected = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=application / "release/shell-compatibility.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=application / "release/compatibility-lock.json",
            shell_archive_path=application / "release/shell.tar.gz",
            core_wheel_path=application / "release/core.whl",
            integration_contract_path=application / "release/contract.md",
            app_home=home,
        ),
        "00000000-0000-0000-0000-000000000001",
        application / "runtime/bin/python3.14",
    )
    shared = SharedPackageRegistration.for_selection(paths, selected)
    assert shared is not None
    enabled, failure, starts = False, None, 0
    calls = []

    def command(service, program, *arguments):
        nonlocal enabled
        if program == "/usr/bin/loginctl":
            return subprocess.CompletedProcess([], 0, stdout="no\n")
        operation = arguments[2]  # --user --no-pager precede the operation.
        calls.append(operation)
        if operation == "show":
            values = {
                "LoadState": "loaded" if paths.unit.exists() else "not-found",
                "FragmentPath": str(paths.unit) if paths.unit.exists() else "",
                "DropInPaths": "",
                "NeedDaemonReload": "no",
                "ActiveState": "inactive",
                "SubState": "dead",
                "MainPID": "0",
                "ControlGroup": "",
            }
            return subprocess.CompletedProcess(
                [], 0, stdout="\n".join(f"{key}={value}" for key, value in values.items())
            )
        if operation == "is-enabled":
            if not paths.unit.exists():
                return subprocess.CompletedProcess([], 4, stdout="not-found\n")
            return subprocess.CompletedProcess(
                [], 0 if enabled else 1, stdout="enabled\n" if enabled else "disabled\n"
            )
        if operation == "enable":
            assert shared._observe() in {"preparing", "active"}
            assert load(paths) == selected
            assert read_bytes(paths.unit) == systemd.definition(paths, selected)
            if failure == "enable":
                return subprocess.CompletedProcess([], 1, stdout="")
            enabled = True
        elif operation == "disable":
            assert shared._observe() == "retiring"
            if failure == "disable":
                return subprocess.CompletedProcess([], 1, stdout="")
            enabled = False
        elif operation == "daemon-reload" and failure == "retirement" and not paths.unit.exists():
            return subprocess.CompletedProcess([], 1, stdout="")
        elif operation not in {"stop", "daemon-reload", "reset-failed", "start"}:
            raise AssertionError(f"Unexpected systemd fixture operation: {operation}")
        return subprocess.CompletedProcess([], 0, stdout="")

    def started(*_arguments):
        nonlocal starts
        assert shared._observe() == "active"
        assert enabled and paths.selection.exists() and paths.unit.exists()
        starts += 1
        return {"state": "running", "origin": "http://127.0.0.1:49152"}

    def expect_failure(operation, code):
        try:
            operation()
        except DesktopServiceError as error:
            assert str(error) == code, (str(error), code)
        else:
            raise AssertionError("Expected operation to fail")

    def interrupt_shared_write(phase):
        request = SharedPackageRegistration._request

        def partial(client, *arguments, **options):
            payload = options.get("payload", b"")
            if arguments[0] == "change" and payload.endswith(f"\n{phase}\n".encode()):
                candidate = payload[int(arguments[1]) :]
                staging = application.parent / f".{application.name}.branespace-consumers"
                staging /= f"{os.getuid()}-{paths.label}.next"
                staging.write_bytes(candidate[: len(candidate) // 2])
                staging.chmod(0o600)
                raise DesktopServiceError("package_registration_unavailable")
            return request(client, *arguments, **options)

        return patch.object(SharedPackageRegistration, "_request", partial)

    with (
        patch.object(management, "select", return_value=selected),
        patch.object(desktop, "select", return_value=selected),
        patch.object(management, "_origin", return_value=None),
        patch.object(management, "_runner_active", return_value=False),
        patch.object(desktop, "running_origin", return_value=None),
        patch.object(desktop, "stop_foreground"),
        patch.object(DesktopSelection, "require_home"),
        patch.object(DesktopSelection, "require_runtime"),
        patch.object(DesktopSelection, "verify_release"),
        patch.object(systemd.SystemdUserService, "_command", autospec=True, side_effect=command),
    ):
        if scenario == "missing_registry":
            with patch.object(management, "_start", side_effect=started):
                expect_failure(
                    lambda: management.install(paths, selected.spec),
                    "package_registration_unavailable",
                )
            assert not paths.selection.exists() and not paths.unit.exists() and not calls
            return {"state": "blocked", "starts": starts}
        if scenario in {"partial_prepare", "partial_activate"}:
            with interrupt_shared_write("preparing" if scenario == "partial_prepare" else "active"):
                expect_failure(
                    lambda: management.install(paths, selected.spec),
                    "package_registration_unavailable",
                )
            assert shared.phase() == "interrupted" and not starts
            if scenario == "partial_prepare":
                assert not paths.selection.exists() and not paths.unit.exists()
            else:
                status = desktop.observation(paths, selected.spec)
                assert status["state"] == "prepared" and status["background_registered"]
                assert status["reason"] == "package_registration_incomplete"
                expect_failure(lambda: management.start(paths), "package_registration_incomplete")
                assert shared.phase() == "interrupted"
        elif scenario == "private_write_failure":
            with (
                patch.object(management, "_start", side_effect=started),
                patch.object(
                    management, "save", side_effect=OSError("injected private write failure")
                ),
            ):
                try:
                    management.install(paths, selected.spec)
                except OSError:
                    pass
                else:
                    raise AssertionError("Expected private write failure")
            assert shared._observe() == "preparing" and not paths.selection.exists()
            assert not paths.unit.exists() and not calls and not starts
        elif scenario == "enable_failure":
            failure = "enable"
            with patch.object(management, "_start", side_effect=started):
                expect_failure(
                    lambda: management.install(paths, selected.spec), "service_operation_unverified"
                )
            assert shared._observe() == "preparing" and not starts and not enabled
            assert paths.selection.exists() and paths.unit.exists()
            status = desktop.observation(paths, selected.spec)
            assert status["state"] == "prepared" and status["background_registered"]
            assert (
                status["reason"] == "package_registration_incomplete"
                and not status["start_at_login"]
            )
            failure = None
        elif scenario == "unregistered_start":
            save(paths, selected)
            from branespace.app.runtime.desktop.files import write_bytes

            write_bytes(paths.unit, systemd.definition(paths, selected))
            before = list(calls)
            expect_failure(lambda: management.start(paths), "package_registration_incomplete")
            assert management.status(paths)["state"] == "prepared"
            assert "start" not in calls[len(before) :]
            with patch.object(runner, "start_web_shell") as launch:
                runner._run_owned(paths)
            launch.assert_not_called()
            assert runner.read_state(paths)["state"] == "needs_attention"
            assert shared._observe() is None
            return {"state": "blocked", "starts": starts}
        with patch.object(management, "_start", side_effect=started):
            if scenario in {"enable_failure", "partial_activate"}:
                desktop.enable_background(paths, selected.spec)
            else:
                management.install(paths, selected.spec)
        assert shared._observe() == "active" and starts == 1
        status = management.status(paths)
        assert status["registered"] and status["start_at_login"] and status["state"] == "stopped"
        if scenario == "partial_retire":
            with interrupt_shared_write("retiring"):
                expect_failure(
                    lambda: desktop.disable_background(paths, selected.spec),
                    "package_registration_unavailable",
                )
            assert shared.phase() == "interrupted"
            status = desktop.observation(paths, selected.spec)
            assert status["state"] == "needs_attention" and status["background_registered"]
            assert status["reason"] == "package_registration_retiring"
            expect_failure(
                lambda: desktop.enable_background(paths, selected.spec),
                "package_registration_retiring",
            )
            with patch.object(runner, "start_web_shell") as launch:
                runner._run_owned(paths)
            launch.assert_not_called()
            assert shared.phase() == "interrupted"
        if scenario == "selection_changed":
            replacement = replace(
                selected,
                spec=replace(
                    selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            )
            changed = SharedPackageRegistration.for_selection(paths, replacement)
            expect_failure(changed.require_active, "registration_changed")
            assert shared._observe() == "active" and load(paths) == selected
        if scenario in {"disable_failure", "retirement_failure"}:
            failure = "disable" if scenario == "disable_failure" else "retirement"
            expect_failure(lambda: management.remove(paths), "service_operation_unverified")
            assert shared._observe() == "retiring" and paths.selection.exists()
            status = desktop.observation(paths, selected.spec)
            assert status["state"] == "needs_attention" and status["background_registered"]
            assert (
                status["reason"] == "package_registration_retiring" and not status["start_at_login"]
            )
            expect_failure(lambda: management.start(paths), "package_registration_retiring")
            expect_failure(
                lambda: desktop.enable_background(paths, selected.spec),
                "package_registration_retiring",
            )
            if failure == "retirement":
                assert not paths.unit.exists() and not enabled
                assert sentinel.read_bytes() == b"retained instance payload"
            else:
                assert paths.unit.exists() and enabled
            failure = None
        if scenario == "removal_ack_lost":
            request = SharedPackageRegistration._request

            def unacknowledged(client, *arguments, **options):
                result = request(client, *arguments, **options)
                if arguments[0] == "change" and arguments[-1] == "0":
                    assert result == (1, b"")
                    raise DesktopServiceError("service_operation_unverified")
                return result

            with patch.object(SharedPackageRegistration, "_request", unacknowledged):
                expect_failure(lambda: management.remove(paths), "service_operation_unverified")
            assert shared.phase() is None and paths.selection.exists() and not paths.unit.exists()
            status = desktop.observation(paths, selected.spec)
            assert status["reason"] == "package_registration_retiring"
            expect_failure(
                lambda: desktop.enable_background(paths, selected.spec),
                "package_registration_retiring",
            )
        if scenario == "private_cleanup_failure":
            remove_file = management.remove_file

            def incomplete_cleanup(path):
                if path == paths.state:
                    raise DesktopServiceError("service_operation_unverified")
                remove_file(path)

            with patch.object(management, "remove_file", side_effect=incomplete_cleanup):
                expect_failure(lambda: management.remove(paths), "service_operation_unverified")
            assert (
                shared.phase() is None and not paths.selection.exists() and not paths.unit.exists()
            )
            assert runner.read_state(paths)["reason"] == runner.REGISTRATION_RETIRING
            assert starts == 1 and sentinel.read_bytes() == b"retained instance payload"
            with patch.object(management, "_start", side_effect=started):
                management.install(paths, selected.spec)
            assert runner.read_state(paths)["reason"] == ""
        desktop.disable_background(paths, selected.spec)
        assert (
            shared._observe() is None and not paths.selection.exists() and not paths.unit.exists()
        )
        assert not enabled and sentinel.read_bytes() == b"retained instance payload"
        return {"state": "removed", "starts": starts}


if __name__ == "__main__":
    import sys

    print(json.dumps(exercise(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])))
