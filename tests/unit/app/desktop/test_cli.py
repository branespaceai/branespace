import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.desktop import application as command
from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.runner import read_state
from tests.unit.app.desktop.fixtures import prepared


def _desktop(paths, action, *options):
    with io.StringIO() as output, contextlib.redirect_stdout(output):
        code = main(
            [
                "shell",
                "desktop",
                action,
                "--resources",
                str(paths.home.parent),
                "--home",
                str(paths.home),
                *options,
            ]
        )
        return code, output.getvalue()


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
            with (
                self.subTest(error=type(error).__name__),
                patch.object(command, "paths_for", return_value=paths),
                patch.object(application, "app_spec", return_value=selected.spec),
                patch.object(command.direct_update, "apply_update", side_effect=error),
            ):
                code, output = _desktop(paths, "normal-update", "--expected-update", "a" * 64)
            expected = {"state": "needs_attention", "reason": reason}
            if isinstance(error, command.direct_update.DirectUpdateIncomplete):
                expected.update(update_id=update_id, phase="registering")
            self.assertEqual((code, json.loads(output)), (1, expected))

    def test_native_backup_passes_exact_app_and_returns_closed_result(self):
        paths, selected = prepared(self)
        for service_state in ("running", "stopped", "needs_attention"):
            with self.subTest(service_state=service_state):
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
                ):
                    code, output = _desktop(
                        paths,
                        "backup",
                        "--destination",
                        str(destination),
                        "--native-tool-directory",
                        str(native_tools),
                    )
                self.assertEqual(code, 0)
                self.assertEqual(
                    json.loads(output),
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
                with (
                    patch.object(command, "paths_for", return_value=paths),
                    patch.object(application, "app_spec", return_value=selected.spec),
                    patch.object(command.personal_backup, "create_backup", side_effect=error),
                ):
                    code, output = _desktop(
                        paths, "backup", "--destination", str(paths.home.parent / "archive")
                    )
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(output), {"state": "needs_attention", "reason": reason})

    def _assert_prepared(self, code, output):
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output),
            {
                "state": "prepared",
                "reason": "",
                "start_at_login": False,
                "background_registered": False,
            },
        )

    def test_desktop_disable_retains_update_participation_without_storage_admission(self):
        paths, selected = prepared(self)
        LaunchAgent(paths).publish(selected)
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application.management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
            patch.object(application, "running_origin", return_value=None),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
        ):
            code, output = _desktop(paths, "disable")
        self._assert_prepared(code, output)
        self.assertTrue(application.update_only(paths, application.load(paths)))
        self.assertFalse(paths.plist.exists())
        self.assertTrue(paths.home.is_dir())
        stop.assert_called_once_with(paths)
        foreground.assert_called_once_with(paths)
        storage.assert_not_called()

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
            with (
                self.subTest(expected=expected),
                patch.object(command, "paths_for", return_value=paths),
                patch.object(application, "app_spec", return_value=selected.spec),
                patch.object(application, "has_active_browser_binding", return_value=active),
            ):
                code, output = _desktop(paths, "pairing-status")
            self.assertEqual((code, json.loads(output)), (0, {"state": expected}))

        events = []

        def fake_launch(spec, **kwargs):
            events.append("launch")
            kwargs["on_ready"]()
            return 0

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
        ):
            code, output = _desktop(paths, "pair")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output), {"state": "pairing_opened"})
        self.assertEqual(events, ["launch", "remember", "pair"])
