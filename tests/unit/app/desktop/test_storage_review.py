import contextlib
import io
import json
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, Mock, patch

from branespace.app.cli.commands.desktop import application as command
from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.desktop.selection import DesktopSelection
from branespace.app.runtime.desktop.systemd import SystemdUserService
from tests.unit.app.desktop.fixtures import prepared


class DesktopStorageReviewTests(unittest.TestCase):
    def test_review_verifies_before_stopping_and_only_selects_explicit_setup(self):
        paths, selected = prepared(self)
        phases = []
        with (
            patch.object(
                application,
                "verify_web_shell_release",
                side_effect=lambda **_: phases.append("verify"),
            ),
            patch.object(
                application.management, "stop", side_effect=lambda _: phases.append("service_stop")
            ),
            patch.object(
                application,
                "stop_foreground",
                side_effect=lambda _: phases.append("foreground_stop"),
            ),
            patch.object(application, "select_core_storage") as storage,
        ):
            result = application.storage_review_spec(paths, selected.spec)
        self.assertEqual(phases, ["verify", "service_stop", "foreground_stop"])
        self.assertEqual(result, replace(selected.spec, storage_setup=True))
        storage.assert_not_called()

    def test_unregistered_review_does_not_create_a_login_registration(self):
        paths, selected = prepared(self)
        paths.selection.unlink()
        with (
            patch.object(application, "verify_web_shell_release"),
            patch.object(application.management, "stop") as service_stop,
            patch.object(application, "stop_foreground") as foreground_stop,
        ):
            application.storage_review_spec(paths, selected.spec)
        service_stop.assert_not_called()
        foreground_stop.assert_called_once_with(paths)
        self.assertFalse(paths.selection.exists())

    def test_review_cannot_replace_a_registered_release_or_select_another_home(self):
        paths, selected = prepared(self)
        for spec in (
            replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
            replace(selected.spec, app_home=paths.home.parent / "other"),
            replace(selected.spec, rebind_origin=True),
        ):
            with (
                self.subTest(spec=spec),
                patch.object(application, "verify_web_shell_release") as verify,
                patch.object(application.management, "stop") as stop,
                self.assertRaises(DesktopServiceError),
            ):
                application.storage_review_spec(paths, spec)
            verify.assert_not_called()
            stop.assert_not_called()

    def test_invalid_release_and_uncertain_service_stop_never_advance(self):
        paths, selected = prepared(self)
        for phase in ("verify", "stop"):
            with (
                self.subTest(phase=phase),
                patch.object(
                    application,
                    "verify_web_shell_release",
                    side_effect=RuntimeError("invalid") if phase == "verify" else None,
                ),
                patch.object(
                    application.management,
                    "stop",
                    side_effect=DesktopServiceError("service_stop_unverified")
                    if phase == "stop"
                    else None,
                ) as stop,
                patch.object(application, "stop_foreground") as foreground_stop,
                self.assertRaises(RuntimeError),
            ):
                application.storage_review_spec(paths, selected.spec)
            if phase == "verify":
                stop.assert_not_called()
            foreground_stop.assert_not_called()

    def test_resume_verifies_storage_before_settling_and_starting_existing_service(self):
        paths, selected = prepared(self)
        phases = []
        with (
            patch.object(
                DesktopSelection, "verify_release", side_effect=lambda: phases.append("verify")
            ),
            patch.object(
                application,
                "select_core_storage",
                side_effect=lambda _: (
                    phases.append("storage")
                    or MagicMock(__exit__=Mock(side_effect=lambda *_: phases.append("close")))
                ),
            ),
            patch.object(
                application, "stop_foreground", side_effect=lambda _: phases.append("settle")
            ),
            patch.object(
                application.management,
                "_start",
                side_effect=lambda *_: phases.append("start") or {"state": "running"},
            ),
        ):
            self.assertEqual(
                application.resume_background(paths, selected.spec), {"state": "running"}
            )
        self.assertEqual(phases, ["verify", "storage", "close", "settle", "start"])

    def test_unconfirmed_readiness_close_prevents_foreground_stop_and_service_start(self):
        paths, selected = prepared(self)
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(application, "select_core_storage") as storage,
            patch.object(application, "stop_foreground") as stop,
            patch.object(application.management, "_start") as start,
        ):
            storage.return_value.__exit__.side_effect = RuntimeError("cleanup unconfirmed")
            with self.assertRaisesRegex(RuntimeError, "cleanup unconfirmed"):
                application.resume_background(paths, selected.spec)
            stop.assert_not_called()
            start.assert_not_called()

    def test_failed_maintenance_or_uncertain_foreground_stop_cannot_resume(self):
        paths, selected = prepared(self)
        for phase in ("storage", "settle"):
            with (
                self.subTest(phase=phase),
                patch.object(DesktopSelection, "verify_release"),
                patch.object(
                    application,
                    "select_core_storage",
                    side_effect=RuntimeError("unsettled") if phase == "storage" else None,
                ),
                patch.object(
                    application,
                    "stop_foreground",
                    side_effect=DesktopServiceError("service_stop_unverified")
                    if phase == "settle"
                    else None,
                ) as stop,
                patch.object(application.management, "_start") as start,
                self.assertRaises(RuntimeError),
            ):
                application.resume_background(paths, selected.spec)
            if phase == "storage":
                stop.assert_not_called()
            start.assert_not_called()

    def test_resume_cannot_create_an_unrequested_registration(self):
        paths, selected = prepared(self)
        paths.selection.unlink()
        with (
            patch.object(application, "select_core_storage") as storage,
            patch.object(application.management, "_start") as start,
            self.assertRaisesRegex(DesktopServiceError, "service_registration_required"),
        ):
            application.resume_background(paths, selected.spec)
        storage.assert_not_called()
        start.assert_not_called()

    def test_linux_resume_uses_systemd_only_after_storage_and_foreground_settlement(self):
        paths, selected = prepared(self, platform="linux")
        for phase in ("storage", "settle", "success"):
            with (
                self.subTest(phase=phase),
                patch.object(DesktopSelection, "verify_release"),
                patch.object(
                    application,
                    "select_core_storage",
                    side_effect=RuntimeError("unavailable") if phase == "storage" else None,
                ),
                patch.object(
                    application,
                    "stop_foreground",
                    side_effect=DesktopServiceError("service_stop_unverified")
                    if phase == "settle"
                    else None,
                ) as settle,
                patch.object(application.management, "_start", return_value={}) as start,
            ):
                if phase == "success":
                    self.assertEqual(application.resume_background(paths, selected.spec), {})
                    start.assert_called_once()
                    actual_paths, manager = start.call_args.args
                    self.assertEqual(actual_paths, paths)
                    self.assertIsInstance(manager, SystemdUserService)
                    self.assertEqual(manager.paths, paths)
                else:
                    with self.assertRaises(RuntimeError):
                        application.resume_background(paths, selected.spec)
                    start.assert_not_called()
                    if phase == "storage":
                        settle.assert_not_called()

    def test_completed_review_is_foreground_without_starting_or_reading_storage(self):
        paths, selected = prepared(self)
        with (
            patch.object(
                application.management,
                "status",
                return_value={
                    "state": "needs_attention",
                    "reason": "startup_failed",
                    "start_at_login": True,
                },
            ),
            patch.object(application, "running_origin", return_value="http://127.0.0.1:49152"),
            patch.object(application, "select_core_storage") as storage,
            patch.object(application.management, "start") as start,
        ):
            self.assertEqual(
                application.observation(paths, selected.spec),
                {
                    "state": "foreground",
                    "reason": "",
                    "start_at_login": True,
                    "background_registered": True,
                },
            )
        storage.assert_not_called()
        start.assert_not_called()

    def test_open_attaches_to_reviewed_foreground_without_starting_a_second_core(self):
        paths, selected = prepared(self)
        opener = Mock()
        with (
            patch.object(DesktopSelection, "verify_release") as verify,
            patch.object(application, "running_origin", return_value="http://127.0.0.1:49152"),
            patch.object(application.management, "start") as start,
        ):
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
        verify.assert_called_once()
        start.assert_not_called()
        opener.assert_called_once_with("http://127.0.0.1:49152")

    def invoke(self, action, paths):
        return main(
            [
                "shell",
                "desktop",
                action,
                "--resources",
                str(paths.home.parent / "resources"),
                "--home",
                str(paths.home),
            ]
        )

    def test_real_cli_review_bypasses_normal_runtime_admission_and_uses_setup_sink(self):
        paths, selected = prepared(self)
        reviewed = replace(selected.spec, storage_setup=True)
        output = io.StringIO()
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application, "storage_review_spec", return_value=reviewed) as review,
            patch.object(application, "open_running") as open_running,
            patch.object(command, "launch_web_shell", return_value=0) as launch,
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(self.invoke("storage-review", paths), 0)
        review.assert_called_once_with(paths, selected.spec)
        open_running.assert_not_called()
        storage.assert_not_called()
        self.assertEqual(launch.call_args.args, (reviewed,))
        self.assertTrue(callable(launch.call_args.kwargs["setup_launch_sink"]))
        self.assertIsNone(launch.call_args.kwargs["paired_origin_sink"])
        self.assertEqual(json.loads(output.getvalue()), {"state": "opened"})

    def test_native_open_hands_the_ready_paired_origin_to_the_default_browser(self):
        paths, selected = prepared(self)
        origin = "http://127.0.0.1:49152"

        def launch(spec, *, paired_origin_sink, **options):
            self.assertEqual(spec, selected.spec)
            paired_origin_sink(origin)
            return 0

        for error, code, reply in (
            (None, 0, {"state": "opened"}),
            (
                OSError("private browser detail"),
                1,
                {"state": "needs_attention", "reason": "operation_failed"},
            ),
        ):
            with (
                self.subTest(unavailable=error is not None),
                patch.object(command, "paths_for", return_value=paths),
                patch.object(application, "app_spec", return_value=selected.spec),
                patch.object(application, "open_running", return_value=False),
                patch.object(command, "launch_web_shell", side_effect=launch),
                patch(
                    "branespace.app.cli.commands.common.web_shell._open_browser_url",
                    side_effect=error,
                ) as browser,
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(self.invoke("open", paths), code)
                self.assertEqual(json.loads(output.getvalue()), reply)
                browser.assert_called_once_with(origin, browser="default")

    def test_cli_uncertain_review_stop_does_not_launch_or_expose_private_text(self):
        paths, selected = prepared(self)
        output = io.StringIO()
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(
                application, "storage_review_spec", side_effect=RuntimeError("private-canary")
            ),
            patch.object(command, "launch_web_shell") as launch,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(self.invoke("storage-review", paths), 1)
        launch.assert_not_called()
        self.assertEqual(
            json.loads(output.getvalue()),
            {"state": "needs_attention", "reason": "operation_failed"},
        )

    def test_cli_stop_settles_review_foreground_even_with_existing_registration(self):
        paths, selected = prepared(self)
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=selected.spec),
            patch.object(application.management, "stop") as service_stop,
            patch.object(application, "stop_foreground") as foreground_stop,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(self.invoke("stop", paths), 0)
        service_stop.assert_called_once_with(paths)
        foreground_stop.assert_called_once_with(paths)
