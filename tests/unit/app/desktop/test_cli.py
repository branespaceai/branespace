import contextlib
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.desktop import application as command
from branespace.app.cli.main import main, parse_args
from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.runner import read_state
from tests.unit.app.desktop.fixtures import prepared


class DesktopCliTests(unittest.TestCase):
    def test_normal_update_failure_protocol_is_closed_and_never_reports_stopped(self):
        from uuid import uuid4

        paths, selected = prepared(self)
        update_id = str(uuid4())
        cases = (
            (
                command.direct_update.DirectUpdateIncomplete(update_id, "registering"),
                "update_incomplete",
            ),
            (RuntimeError("private-provider-detail"), "operation_failed"),
            (KeyboardInterrupt("private-provider-detail"), "update_incomplete"),
        )
        for error, reason in cases:
            output = io.StringIO()
            with (
                self.subTest(error=type(error).__name__),
                patch.object(command, "paths_for", return_value=paths),
                patch.object(application, "app_spec", return_value=selected.spec),
                patch.object(command.direct_update, "apply_update", side_effect=error),
                contextlib.redirect_stdout(output),
            ):
                code = main(
                    [
                        "shell",
                        "desktop",
                        "normal-update",
                        "--resources",
                        str(paths.home.parent),
                        "--home",
                        str(paths.home),
                        "--expected-update",
                        "a" * 64,
                    ]
                )
            expected = {"state": "needs_attention", "reason": reason}
            if isinstance(error, command.direct_update.DirectUpdateIncomplete):
                expected.update(update_id=update_id, phase="registering")
            self.assertEqual((code, json.loads(output.getvalue())), (1, expected))

    def test_native_backup_passes_exact_app_and_returns_closed_result(self):
        paths, selected = prepared(self)
        for service_state in ("running", "stopped", "needs_attention"):
            with self.subTest(service_state=service_state):
                output = io.StringIO()
                destination = paths.home.parent / "archive"
                native_tools = paths.home.parent / "database-tools"
                with (
                    patch.object(command, "paths_for", return_value=paths),
                    patch.object(application, "app_spec", return_value=selected.spec),
                    patch.object(
                        command.personal_backup,
                        "create_backup",
                        return_value=SimpleNamespace(service_state=service_state),
                    ) as backup,
                    contextlib.redirect_stdout(output),
                ):
                    code = main(
                        [
                            "shell",
                            "desktop",
                            "backup",
                            "--resources",
                            str(paths.home.parent),
                            "--home",
                            str(paths.home),
                            "--destination",
                            str(destination),
                            "--native-tool-directory",
                            str(native_tools),
                        ]
                    )
                self.assertEqual(code, 0)
                self.assertEqual(
                    json.loads(output.getvalue()),
                    {
                        "state": "backup_retained",
                        "service_state": service_state,
                    },
                )
                backup.assert_called_once_with(
                    home=paths.home,
                    directory=destination,
                    native_tool_directory=native_tools,
                    expected_spec=selected.spec,
                )

    def test_native_backup_reports_postponement_and_redacts_provider_failure(self):
        paths, selected = prepared(self)
        cases = (
            (command.personal_backup.BackupPostponed("private-detail"), "backup_postponed"),
            (RuntimeError("private-detail"), "backup_failed"),
            (KeyboardInterrupt("private-detail"), "backup_failed"),
        )
        for error, reason in cases:
            with self.subTest(reason=reason):
                output = io.StringIO()
                with (
                    patch.object(command, "paths_for", return_value=paths),
                    patch.object(application, "app_spec", return_value=selected.spec),
                    patch.object(command.personal_backup, "create_backup", side_effect=error),
                    contextlib.redirect_stdout(output),
                ):
                    code = main(
                        [
                            "shell",
                            "desktop",
                            "backup",
                            "--resources",
                            str(paths.home.parent),
                            "--home",
                            str(paths.home),
                            "--destination",
                            str(paths.home.parent / "archive"),
                        ]
                    )
                self.assertEqual(code, 1)
                self.assertEqual(
                    json.loads(output.getvalue()), {"state": "needs_attention", "reason": reason}
                )

    def test_linux_desktop_status_uses_real_paths_without_opening_storage(self):
        paths, selected = prepared(self, platform="linux")
        paths.selection.unlink()
        output = io.StringIO()
        with (
            patch("sys.platform", "linux"),
            patch("pathlib.Path.home", return_value=paths.user_home),
            patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application, "running_origin", return_value=None),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "status",
                    "--resources",
                    str(paths.home.parent),
                    "--home",
                    str(paths.home),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "state": "prepared",
                "reason": "",
                "start_at_login": False,
                "background_registered": False,
            },
        )
        storage.assert_not_called()
        self.assertFalse(paths.selection.exists())

    def test_desktop_disable_retains_update_participation_without_storage_admission(self):
        paths, selected = prepared(self)
        LaunchAgent(paths).publish(selected)
        output = io.StringIO()
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application.management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
            patch.object(application, "running_origin", return_value=None),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "disable",
                    "--resources",
                    str(paths.home.parent),
                    "--home",
                    str(paths.home),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "state": "prepared",
                "reason": "",
                "start_at_login": False,
                "background_registered": False,
            },
        )
        self.assertTrue(application.update_only(paths, application.load(paths)))
        self.assertFalse(paths.plist.exists())
        self.assertTrue(paths.home.is_dir())
        stop.assert_called_once_with(paths)
        foreground.assert_called_once_with(paths)
        storage.assert_not_called()

    def test_linux_desktop_cannot_inspect_or_execute_macos_bundle_replacement(self):
        paths, _ = prepared(self, platform="linux")
        for action in ("replacement-plan", "replace-app"):
            output = io.StringIO()
            with (
                self.subTest(action=action),
                patch("sys.platform", "linux"),
                patch.object(application, "app_spec") as spec,
                patch.object(command.replacement, "inspect") as inspect,
                patch.object(command.replacement, "apply") as apply,
                contextlib.redirect_stdout(output),
            ):
                code = main(
                    [
                        "shell",
                        "desktop",
                        action,
                        "--resources",
                        str(paths.home.parent),
                        "--home",
                        str(paths.home),
                    ]
                )
            self.assertEqual(code, 1)
            self.assertEqual(
                json.loads(output.getvalue()),
                {"state": "needs_attention", "reason": "macos_user_required"},
            )
            spec.assert_not_called()
            inspect.assert_not_called()
            apply.assert_not_called()

    def test_real_quiet_entry_owns_failure_without_global_storage_admission(self):
        paths, _selected = prepared(self)
        output, error = io.StringIO(), io.StringIO()
        with (
            patch("branespace.app.cli.commands.desktop.service.paths_for", return_value=paths),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(error),
        ):
            self.assertEqual(main(["shell", "service", "run", "--home", str(paths.home)]), 0)
        storage.assert_not_called()
        self.assertEqual(read_state(paths)["reason"], "startup_failed")
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(error.getvalue(), "")
        self.assertEqual(list((paths.home / "data").iterdir()), [])

    def test_status_and_removal_remain_available_without_opening_the_database(self):
        paths, _selected = prepared(self)
        for action in ("status", "stop", "remove"):
            with (
                self.subTest(action=action),
                patch("branespace.app.cli.commands.desktop.service.paths_for", return_value=paths),
                patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
                patch("branespace.app.runtime.desktop.management." + action, return_value={}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(["shell", "service", action, "--home", str(paths.home)]), 0)
                storage.assert_not_called()

    def test_open_starts_and_uses_only_returned_nonsecret_origin(self):
        stdout = io.StringIO()
        with (
            patch("branespace.app.cli.commands.desktop.service.paths_for"),
            patch(
                "branespace.app.runtime.desktop.management.start",
                return_value={"origin": "http://127.0.0.1:49152", "state": "running"},
            ),
            patch("branespace.app.cli.commands.common.web_shell._open_browser_url") as open_url,
            contextlib.redirect_stdout(stdout),
        ):
            self.assertEqual(main(["shell", "service", "open", "--browser", "safari"]), 0)
        open_url.assert_called_once_with("http://127.0.0.1:49152", browser="safari")
        self.assertNotIn("handoff", stdout.getvalue())

    def test_closed_install_parser_requires_release_selection(self):
        args = parse_args(
            [
                "shell",
                "service",
                "install",
                "--shell-artifact",
                "/tmp/shell.tar.gz",
                "--shell-compatibility",
                "/tmp/record.json",
                "--core-wheel",
                "/tmp/core.whl",
                "--core-compatibility-lock",
                "/tmp/lock.json",
                "--integration-contract",
                "/tmp/contract.md",
                "--expected-shell-compatibility-sha256",
                "sha256:" + "1" * 64,
            ]
        )
        self.assertEqual(args.service_action, "install")
        self.assertFalse(hasattr(args, "storage_setup"))

    def test_errors_never_echo_private_causes(self):
        error = io.StringIO()
        with (
            patch(
                "branespace.app.cli.commands.desktop.service.paths_for",
                side_effect=DesktopServiceError("private-handoff-canary"),
            ),
            contextlib.redirect_stderr(error),
        ):
            self.assertEqual(main(["shell", "service", "status"]), 1)
        self.assertNotIn("canary", error.getvalue())

    def test_pairing_status_and_cold_pair_use_closed_protocol_and_supervise_when_stopped(self):
        paths, selected = prepared(self)
        paths.selection.unlink()
        for active, expected in ((False, "pairing_pending"), (True, "paired")):
            output = io.StringIO()
            with (
                self.subTest(expected=expected),
                patch.object(command, "paths_for", return_value=paths),
                patch.object(application, "app_spec", return_value=selected.spec),
                patch.object(application, "has_active_browser_binding", return_value=active),
                contextlib.redirect_stdout(output),
            ):
                code = main(
                    [
                        "shell",
                        "desktop",
                        "pairing-status",
                        "--resources",
                        str(paths.home.parent),
                        "--home",
                        str(paths.home),
                    ]
                )
            self.assertEqual((code, json.loads(output.getvalue())), (0, {"state": expected}))

        events = []

        def fake_launch(spec, **kwargs):
            events.append("launch")
            kwargs["on_ready"]()
            return 0

        output = io.StringIO()
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application, "running_origin", return_value=None),
            patch.object(
                command.management,
                "remember",
                side_effect=lambda *a, **kw: events.append("remember"),
            ),
            patch.object(command, "launch_web_shell", side_effect=fake_launch),
            patch(
                "branespace.app.cli.commands.common.web_shell.run_web_shell_pair",
                side_effect=lambda _args: (events.append("pair"), 0)[1],
            ),
            contextlib.redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "pair",
                    "--resources",
                    str(paths.home.parent),
                    "--home",
                    str(paths.home),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), {"state": "pairing_opened"})
        self.assertEqual(events, ["launch", "remember", "pair"])
