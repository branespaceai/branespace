import os
import shlex
import socket
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch

from branespace.app.runtime.desktop import management, runner, systemd
from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
from branespace.app.runtime.desktop.selection import load, paths_for, save
from branespace.app.runtime.desktop.systemd import SystemdUserService, definition
from tests.unit.app.desktop.fixtures import NormalDirectUpdateFixture, prepared


def state(paths, **changes):
    return {
        "LoadState": "loaded",
        "FragmentPath": str(paths.unit),
        "DropInPaths": "",
        "NeedDaemonReload": "no",
        "ActiveState": "inactive",
        "SubState": "dead",
        "MainPID": "0",
        "ControlGroup": "",
        **changes,
    }


def result(text="", code=0):
    return subprocess.CompletedProcess([], code, text, "")


@unittest.skipUnless(
    sys.platform in {"linux", "darwin"}
    and os.getuid() != 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1",
    "disposable unelevated POSIX runtime retirement only",
)
class RunningRetirementTests(NormalDirectUpdateFixture, unittest.TestCase):
    def test_running_core_and_shell_retire_without_signal_or_data_removal(self):
        from uuid import uuid4

        from branespace.app.runtime.custody.registrations import registered_consumers
        from branespace.app.runtime.custody.updates import _PackageOwnerRetirement
        from branespace.app.runtime.desktop.launchd import LaunchAgent
        from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata

        self.start_real_service()
        sentinel = self.home / "kept-physical-file"
        sentinel.write_bytes(b"keep owner data")
        enabled = True

        def native_state(service):
            present = service.paths.unit.exists()
            active = self.service.poll() is None
            return state(
                service.paths,
                LoadState="loaded" if present else "not-found",
                FragmentPath=str(service.paths.unit) if present else "",
                ActiveState="active" if active else "inactive",
                MainPID=str(self.service.pid) if active else "0",
                ControlGroup="/fixture" if active else "",
            )

        def command(service, action, *arguments):
            nonlocal enabled
            if action == "disable":
                self.assertIsNotNone(self.service.poll())
                enabled = False
            elif action == "is-enabled":
                return result("disabled\n", 1) if not enabled else result("enabled\n")
            elif action != "daemon-reload":
                self.fail(f"Retirement must not signal or restart the service: {action}")
            return result()

        def launchd_command(service, action, target, **_kwargs):
            nonlocal enabled
            if action == "print" and target == service.domain:
                return 0
            if action == "print" and target == service.target:
                return 0 if enabled else 113
            if action == "bootout" and target == service.target:
                # This models only unloading a dormant launchd job. Actual
                # Core/Shell settlement is real. The native holder acknowledges
                # takeover immediately before exiting; no fixture command signals
                # it, and the final wait below must still observe a normal exit.
                self.assertEqual(
                    {item.state for item in participant.group.observations}, {"stopped"}
                )
                enabled = False
                return 0
            self.fail(f"Unexpected native retirement action: {action}")

        with (
            patch.object(SystemdUserService, "_state", native_state),
            patch.object(SystemdUserService, "command", command),
            patch.object(LaunchAgent, "command", launchd_command),
            registered_consumers(self.paths, self.app) as snapshot,
        ):
            participant = _PackageOwnerRetirement(self.paths, snapshot, str(uuid4()), "a" * 64)
            try:
                self.assertEqual(participant.prepare(), "ready")
                participant.retire()
                self.assertEqual(participant.state, "completed")
            finally:
                participant.close()
        self.assertEqual(self.service.wait(timeout=5), 0)
        self.assertFalse(self.paths.selection.exists())
        self.assertFalse(
            (self.paths.plist if sys.platform == "darwin" else self.paths.unit).exists()
        )
        self.assertFalse(self.paths.state.exists())
        self.assertEqual(load_installed_runtime_metadata(self.home), self.metadata)
        self.assertEqual(sentinel.read_bytes(), b"keep owner data")


class SystemdUserServiceTests(unittest.TestCase):
    def test_remembered_workspace_requires_a_genuinely_absent_login_unit(self):
        paths, _ = prepared(self, platform="linux")
        service = SystemdUserService(paths)
        absent = state(paths, LoadState="not-found", FragmentPath="")
        with patch.object(service, "_state", return_value=absent) as observed:
            service.require_absent()
            for key, value in (
                ("LoadState", "loaded"),
                ("FragmentPath", str(paths.unit)),
                ("DropInPaths", "/etc/systemd/user/override.conf"),
                ("NeedDaemonReload", "yes"),
                ("ActiveState", "activating"),
                ("MainPID", "374"),
                ("ControlGroup", "/user.slice/retained.service"),
            ):
                observed.return_value = {**absent, key: value}
                with (
                    self.subTest(key=key),
                    self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
                ):
                    service.require_absent()

    def test_registration_owns_and_retires_its_empty_timeout_mask(self):
        paths, selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        mask = agent._timeout_mask()

        def native_state():
            return (
                state(paths, DropInPaths=shlex.quote(str(mask)))
                if paths.unit.exists()
                else state(paths, LoadState="not-found", FragmentPath="")
            )

        with (
            patch.object(agent, "require_login_profile"),
            patch.object(agent, "_state", side_effect=native_state),
            patch.object(agent, "_checked"),
            patch.object(agent, "enabled", return_value=True),
            patch.object(agent, "_require_disabled"),
        ):
            agent.publish(selected)
            self.assertEqual(mask.read_bytes(), b"")
            self.assertEqual(mask.stat().st_mode & 0o777, 0o600)
            self.assertEqual(mask.parent.stat().st_mode & 0o777, 0o700)
            agent.require_definition(selected)
            agent.remove()
        self.assertFalse(paths.unit.exists())
        self.assertFalse(mask.parent.exists())

    def test_only_exact_owned_empty_dropin_is_admitted(self):
        paths, selected = prepared(self, platform="linux")
        paths = replace(paths, user_home=paths.user_home / "space user")
        paths.user_home.mkdir(mode=0o700)
        paths.prepare()
        agent = SystemdUserService(paths)
        mask = agent._timeout_mask()
        mask.parent.mkdir(mode=0o700)
        write_bytes(mask, b"")
        write_bytes(paths.unit, definition(paths, selected))
        quoted = shlex.quote(str(mask))
        with patch.object(agent, "_state", return_value=state(paths, DropInPaths=quoted)):
            agent.require_definition(selected)
        for value in (
            quoted + " " + quoted,
            quoted + " /another/override.conf",
            "/usr/lib/systemd/user/service.d/10-timeout-abort.conf",
            '"unterminated',
        ):
            with (
                self.subTest(value=value),
                patch.object(agent, "_state", return_value=state(paths, DropInPaths=value)),
                self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
            ):
                agent.require_definition(selected)
        write_bytes(mask, b"[Service]\nExecStart=/unreviewed/command\n", replace=True)
        with (
            patch.object(agent, "_state", return_value=state(paths, DropInPaths=quoted)),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            agent.require_definition(selected)
        mask.unlink()
        with (
            patch.object(agent, "_state", return_value=state(paths, DropInPaths=quoted)),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            agent.require_definition(selected)

    def test_foreign_dropin_files_are_preserved_before_native_mutation(self):
        paths, selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        mask = agent._timeout_mask()
        mask.parent.mkdir(mode=0o700)
        foreign = mask.parent / "other.conf"
        write_bytes(foreign, b"")
        for operation in (lambda: agent.publish(selected), agent.remove):
            with (
                patch.object(agent, "require_login_profile"),
                patch.object(agent, "_checked") as changed,
                self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
            ):
                operation()
            changed.assert_not_called()
            self.assertTrue(foreign.exists())
        self.assertFalse(paths.unit.exists())

    def test_unsafe_timeout_mask_cannot_be_read_as_owned_empty_data(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        mask = agent._timeout_mask()
        mask.parent.mkdir(mode=0o700)
        outside = paths.directory / "outside-mask"
        write_bytes(outside, b"")
        mask.symlink_to(outside)
        with self.assertRaises((OSError, DesktopServiceError)):
            agent._require_dropins(shlex.quote(str(mask)))
        self.assertTrue(outside.exists())
        mask.unlink()
        write_bytes(mask, b"")
        mask.chmod(0o666)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            agent._require_dropins(shlex.quote(str(mask)))

    def test_retirement_readiness_never_signals_active_or_foreign_services(self):
        paths, selected = prepared(self, platform="linux")
        write_bytes(paths.unit, definition(paths, selected))
        agent = SystemdUserService(paths)
        for facts in (
            {"ActiveState": "active"},
            {"MainPID": "123"},
            {"ControlGroup": "/user.slice/remaining-descendant"},
            {"FragmentPath": "/another/unit.service"},
            {"DropInPaths": "/another/dropin.conf"},
            {"NeedDaemonReload": "yes"},
        ):
            for action in (
                agent.require_stopped,
                agent.require_retirement_ready,
                agent.settle_retirement,
            ):
                with (
                    self.subTest(facts=facts, action=action.__name__),
                    patch.object(agent, "_state", return_value=state(paths, **facts)),
                    patch.object(agent, "command") as command,
                    self.assertRaises(DesktopServiceError),
                ):
                    action(selected)
                command.assert_not_called()
        with (
            patch.object(agent, "_state", return_value=state(paths)),
            patch.object(agent, "command") as command,
        ):
            agent.require_stopped(selected)
            agent.require_retirement_ready(selected)
            agent.settle_retirement(selected)
        command.assert_not_called()
        self.assertTrue(paths.unit.exists())
        self.assertTrue(paths.selection.exists())

    def test_absent_unit_retirement_retries_disable_and_requires_loaded_state_to_clear(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        mask = agent._timeout_mask()
        mask.parent.mkdir(mode=0o700)
        write_bytes(mask, b"")
        removed = state(paths, LoadState="not-found", FragmentPath="")
        with (
            patch.object(
                agent,
                "_state",
                side_effect=[
                    state(paths, DropInPaths=shlex.quote(str(mask))),
                    removed,
                    removed,
                ],
            ),
            patch.object(
                agent,
                "command",
                side_effect=[
                    result(),
                    result("not-found\n", 4),
                    result(),
                    result("not-found\n", 4),
                ],
            ) as command,
        ):
            agent.remove()
        self.assertEqual(
            command.call_args_list,
            [
                call("disable", "--", agent.target),
                call("is-enabled", "--", agent.target),
                call("daemon-reload"),
                call("is-enabled", "--", agent.target),
            ],
        )
        self.assertFalse(mask.parent.exists())

    def test_missing_unit_does_not_allow_cleanup_of_an_active_or_foreign_job(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        for facts in (
            {"ActiveState": "active"},
            {"MainPID": "123"},
            {"ControlGroup": "/user.slice/remaining-descendant"},
            {"FragmentPath": "/another/unit.service"},
            {"DropInPaths": "/another/dropin.conf"},
            {"LoadState": "error"},
        ):
            with (
                self.subTest(facts=facts),
                patch.object(agent, "_state", return_value=state(paths, **facts)),
                patch.object(agent, "command") as command,
                self.assertRaises(DesktopServiceError),
            ):
                agent.remove()
            command.assert_not_called()
        self.assertTrue(paths.selection.exists())

    def test_unconfirmed_manager_retirement_does_not_report_success(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        with (
            patch.object(agent, "_state", return_value=state(paths)),
            patch.object(agent, "_checked"),
            patch.object(agent, "_require_disabled"),
            self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"),
        ):
            agent.remove()
        self.assertTrue(paths.selection.exists())

    def packaged(self):
        paths, selected = prepared(self, platform="linux")
        application = paths.user_home / "Branespace application"
        (application / "bin").mkdir(mode=0o700, parents=True)
        executable = application / "bin/branespace"
        executable.write_bytes(b"\x7fELFfixture")
        executable.chmod(0o700)
        selected = replace(
            selected,
            interpreter=application / "runtime/bin/python3.14",
            spec=replace(
                selected.spec,
                compatibility_record_path=application / "release/shell-compatibility.json",
            ),
        )
        paths.selection.unlink()  # Replace only this disposable fixture's source selection.
        save(paths, selected)
        return paths, selected, executable

    def test_packaged_service_enters_native_launcher_before_the_runtime(self):
        paths, selected, executable = self.packaged()
        raw = definition(paths, selected).decode()
        self.assertIn(f'ExecStart=:"{executable}" "shell" "service" "run"', raw)
        self.assertNotIn(str(selected.interpreter), raw)
        systemd._require_launch_inputs(selected)
        with (
            patch.object(SystemdUserService, "require_login_profile"),
            patch.object(SystemdUserService, "_checked"),
            patch.object(SystemdUserService, "_state", return_value=state(paths)),
            patch.object(SystemdUserService, "enabled", return_value=True),
        ):
            SystemdUserService(paths).publish(selected)
        self.assertEqual(paths.unit.read_text(), raw)

    def test_missing_or_unsafe_native_launcher_cannot_publish_a_python_fallback(self):
        paths, selected, executable = self.packaged()
        original = executable.read_bytes()
        for case in ("missing", "script", "writable", "link"):
            with self.subTest(case=case):
                executable.unlink()
                if case == "link":
                    executable.symlink_to(Path("missing-entry"))
                elif case != "missing":
                    executable.write_bytes(b"#!/bin/sh\n" if case == "script" else original)
                    executable.chmod(0o722 if case == "writable" else 0o700)
                with (
                    patch.object(SystemdUserService, "_command") as command,
                    self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"),
                ):
                    SystemdUserService(paths).publish(selected)
                command.assert_not_called()
                self.assertFalse(paths.unit.exists())
                executable.unlink(missing_ok=True)
                executable.write_bytes(original)
                executable.chmod(0o700)

    def test_packaged_interpreter_and_release_must_belong_to_the_same_application(self):
        paths, selected, _executable = self.packaged()
        for interpreter in (
            selected.interpreter.with_name("python3"),
            paths.user_home / "other/runtime/bin/python3.14",
        ):
            with (
                self.subTest(interpreter=interpreter),
                self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"),
            ):
                definition(paths, replace(selected, interpreter=interpreter))

    def test_missing_native_image_blocks_start_but_not_exact_registration_cleanup(self):
        paths, selected, executable = self.packaged()
        write_bytes(paths.unit, definition(paths, selected))
        executable.unlink()
        agent = SystemdUserService(paths)
        with (
            patch.object(agent, "_command") as command,
            self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"),
        ):
            agent.start()
        command.assert_not_called()
        with (
            patch.object(
                agent,
                "_state",
                side_effect=lambda: (
                    state(paths)
                    if paths.unit.exists()
                    else state(paths, LoadState="not-found", FragmentPath="")
                ),
            ),
            patch.object(agent, "_checked"),
            patch.object(agent, "_require_disabled"),
        ):
            agent.require_definition(selected)
            agent.remove()
        self.assertFalse(paths.unit.exists())

    def test_platform_paths_keep_macos_identity_and_linux_private_registration_separate(self):
        paths, selected = prepared(self, platform="linux")
        self.assertEqual(paths.unit.parent, paths.user_home / ".config/systemd/user")
        self.assertEqual(
            paths.directory.parent, paths.user_home / ".local/state/branespace/desktop"
        )
        self.assertEqual(paths.label, replace(paths, platform="darwin").label)
        self.assertEqual(load(paths), selected)
        self.assertEqual(paths.directory.stat().st_mode & 0o777, 0o700)
        self.assertIsInstance(management.manager(paths), SystemdUserService)
        with self.assertRaisesRegex(DesktopServiceError, "macos_user_required"):
            _ = paths.plist

    def test_path_selection_rejects_root_unsupported_os_and_custom_systemd_config(self):
        paths, _selected = prepared(self, platform="linux")
        with (
            patch("sys.platform", "linux"),
            patch("os.getuid", return_value=1000),
            patch("pathlib.Path.home", return_value=paths.user_home),
            patch.dict(os.environ, {}, clear=True),
        ):
            self.assertEqual(paths_for(paths.home), paths)
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}):
                self.assertEqual(paths_for(paths.home), paths)
            with self.assertRaisesRegex(DesktopServiceError, "macos_user_required"):
                paths_for(paths.home, macos_only=True)
            with (
                patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/elsewhere"}),
                self.assertRaisesRegex(DesktopServiceError, "service_config_home_unsupported"),
            ):
                paths_for(paths.home)
            with (
                patch("os.getuid", return_value=0),
                self.assertRaisesRegex(DesktopServiceError, "desktop_user_required"),
            ):
                paths_for(paths.home)
            with (
                patch("sys.platform", "win32"),
                self.assertRaisesRegex(DesktopServiceError, "desktop_user_required"),
            ):
                paths_for(paths.home)

    def test_unit_keeps_arguments_literal_and_supervisor_shutdown_ownership(self):
        paths, selected = prepared(self, platform="linux")
        paths = replace(paths, home=paths.home / 'space $PATH %n "quote" \\name')
        selected = replace(selected, interpreter=Path('/opt/space $USER %n "quote"/python'))
        raw = definition(paths, selected).decode()
        self.assertIn('ExecStart=:"/opt/space $USER %%n \\"quote\\"/python"', raw)
        self.assertIn('space $PATH %%n \\"quote\\" \\\\name"', raw)
        for value in (
            "Restart=on-failure",
            "StartLimitBurst=3",
            "KillMode=mixed",
            "SendSIGKILL=no",
            "TimeoutStopFailureMode=terminate",
        ):
            self.assertIn(value, raw)
        for forbidden in ("/bin/sh", "User=", "pair", "storage-setup", "multi-user.target"):
            self.assertNotIn(forbidden, raw)
        with self.assertRaisesRegex(DesktopServiceError, "invalid_selection"):
            definition(replace(paths, home=Path("/tmp/new\nsetting")), selected)

    def test_native_command_ignores_remote_bus_and_runs_without_a_shell(self):
        paths, _selected = prepared(self, platform="linux")
        with (
            patch.dict(
                os.environ, {"DBUS_SESSION_BUS_ADDRESS": "tcp:host=foreign", "TOKEN": "private"}
            ),
            patch("subprocess.run", return_value=result()) as run,
        ):
            SystemdUserService(paths).command("show", "--", paths.unit.name)
        args, kwargs = run.call_args
        self.assertEqual(args[0][:3], ["/usr/bin/systemctl", "--user", "--no-pager"])
        self.assertEqual(
            kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"], f"unix:path=/run/user/{os.getuid()}/bus"
        )
        self.assertNotIn("TOKEN", kwargs["env"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_changed_files_loaded_paths_dropins_or_stale_manager_are_rejected(self):
        paths, selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        write_bytes(paths.unit, definition(paths, selected))
        for changes in (
            {"FragmentPath": "/other/unit"},
            {"DropInPaths": "/other/override.conf"},
            {"NeedDaemonReload": "yes"},
            {"LoadState": "masked"},
        ):
            with (
                self.subTest(changes=changes),
                patch.object(agent, "_state", return_value=state(paths, **changes)),
                self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
            ):
                agent.require_definition(selected)
        write_bytes(paths.unit, b"changed", replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            agent.require_definition(selected)

    def test_no_manager_malformed_or_duplicate_status_never_become_stopped(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        for output in (
            result(code=1),
            result("LoadState=loaded\nLoadState=loaded\n"),
            result("garbage"),
        ):
            with (
                self.subTest(output=output),
                patch.object(agent, "command", return_value=output),
                self.assertRaises(DesktopServiceError),
            ):
                agent.registered()
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("systemctl", 15)),
            self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"),
        ):
            agent.command("start", paths.unit.name)

    def test_existing_lingering_is_never_boot_before_login_permission(self):
        paths, selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        with (
            patch.object(agent, "_command", return_value=result("yes\n")),
            self.assertRaisesRegex(DesktopServiceError, "service_lingering_unsupported"),
        ):
            agent.publish(selected)
        self.assertFalse(paths.unit.exists())
        with (
            patch.object(
                SystemdUserService,
                "require_login_profile",
                side_effect=DesktopServiceError("service_lingering_unsupported"),
            ),
            patch.object(runner, "start_web_shell") as launch,
        ):
            self.assertEqual(runner.run(paths), 0)
        launch.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], "startup_failed")

    def test_disabled_login_registration_stays_disabled_during_explicit_start(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        with patch.object(agent, "command", return_value=result("disabled\n", 1)):
            self.assertFalse(agent.enabled())
        with (
            patch.object(agent, "require_login_profile"),
            patch.object(agent, "_state", return_value=state(paths)),
            patch.object(agent, "command", return_value=result()) as command,
        ):
            agent.start()
        self.assertEqual(
            [call.args[0] for call in command.call_args_list], ["reset-failed", "start"]
        )

    def test_collected_disabled_unit_can_start_but_unknown_or_occupied_unit_cannot(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        for changes in (
            {},
            {"ActiveState": "failed"},
            {"ControlGroup": "/occupied"},
            {"MainPID": "42"},
            {"FragmentPath": "/other"},
        ):
            with (
                self.subTest(changes=changes),
                patch.object(agent, "require_login_profile"),
                patch.object(agent, "command", return_value=result(code=1)),
                patch.object(agent, "_state", return_value=state(paths, **changes)),
                patch.object(agent, "_checked") as checked,
            ):
                if not changes:
                    agent.start()
                    checked.assert_called_once_with("start", "--", agent.target)
                else:
                    with self.assertRaisesRegex(
                        DesktopServiceError, "service_(operation|start)_unverified"
                    ):
                        agent.start()
                    checked.assert_not_called()

    def test_stop_waits_for_cgroup_settlement_and_does_not_repeat_stop(self):
        paths, _selected = prepared(self, platform="linux")
        agent = SystemdUserService(paths)
        with (
            patch.object(agent, "_checked") as checked,
            patch.object(
                agent, "_state", side_effect=[state(paths, ControlGroup="/remaining"), state(paths)]
            ),
            patch("branespace.app.runtime.desktop.systemd.time.sleep") as sleep,
        ):
            agent.stop()
        checked.assert_called_once_with("stop", "--no-block", "--", paths.unit.name)
        sleep.assert_called_once()

    def test_unsettled_native_stop_preserves_registration_and_instance(self):
        paths, selected = prepared(self, platform="linux")
        write_bytes(paths.unit, definition(paths, selected))
        with (
            patch.object(SystemdUserService, "require_definition"),
            patch.object(SystemdUserService, "_checked"),
            patch.object(
                SystemdUserService, "_state", return_value=state(paths, ControlGroup="/remaining")
            ),
            patch("branespace.app.runtime.desktop.systemd.time.monotonic", side_effect=[0, 251]),
            self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"),
        ):
            management.remove(paths)
        self.assertTrue(paths.unit.exists())
        self.assertEqual(load(paths), selected)

    def test_linux_session_bus_environment_validates_private_owned_socket(self):
        uid = os.getuid()
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="bs-") as temp:
            root = Path(temp).resolve()
            runtime = root / str(uid)
            self.assertEqual(systemd.linux_session_bus_environment(root), {})
            runtime.mkdir(mode=0o700)
            self.assertEqual(
                systemd.linux_session_bus_environment(root),
                {"XDG_RUNTIME_DIR": str(runtime)},
            )
            bus = runtime / "bus"
            write_bytes(bus, b"not-a-socket")
            self.assertEqual(
                systemd.linux_session_bus_environment(root),
                {"XDG_RUNTIME_DIR": str(runtime)},
            )
            bus.unlink()
            real_socket = root / "real.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(real_socket))
                bus.symlink_to(real_socket)
                self.assertEqual(
                    systemd.linux_session_bus_environment(root),
                    {"XDG_RUNTIME_DIR": str(runtime)},
                )
                bus.unlink()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(bus))
                expected = {
                    "XDG_RUNTIME_DIR": str(runtime),
                    "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}",
                }
                self.assertEqual(systemd.linux_session_bus_environment(root), expected)
                runtime.chmod(0o755)
                self.assertEqual(systemd.linux_session_bus_environment(root), {})
                runtime.chmod(0o700)
                with patch("branespace.app.runtime.desktop.systemd.os.getuid", return_value=0):
                    self.assertEqual(systemd.linux_session_bus_environment(root), {})
                with patch(
                    "branespace.app.runtime.desktop.systemd.os.geteuid", return_value=uid + 1
                ):
                    self.assertEqual(systemd.linux_session_bus_environment(root), {})
                alias_root = root / "alias"
                alias_root.mkdir(mode=0o700)
                (alias_root / str(uid)).symlink_to(runtime)
                self.assertEqual(systemd.linux_session_bus_environment(alias_root), {})
