import contextlib
import io
import json
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from branespace.app.cli.commands.desktop import application as command
from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application, management, runner
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import DesktopSelection, load
from branespace.app.runtime.desktop.systemd import SystemdUserService, definition
from tests.unit.app.desktop.fixtures import prepared


class DesktopAppUpdateTests(unittest.TestCase):
    def test_linux_update_checks_loaded_unit_and_retains_review_hold(self):
        paths, old = prepared(self, platform="linux")
        unit = definition(paths, old)
        write_bytes(paths.unit, unit)
        spec = replace(old.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64)
        state = {
            "LoadState": "loaded",
            "FragmentPath": str(paths.unit),
            "DropInPaths": "",
            "NeedDaemonReload": "no",
        }
        with patch.object(SystemdUserService, "_state", return_value=state):
            expected = application.observation(paths, spec)["expected_update"]
            for changes in (
                {"DropInPaths": "/other/override.conf"},
                {"FragmentPath": "/other/unit"},
                {"NeedDaemonReload": "yes"},
            ):
                with (
                    self.subTest(changes=changes),
                    patch.object(SystemdUserService, "_state", return_value={**state, **changes}),
                    patch.object(DesktopSelection, "verify_release") as verify,
                    patch.object(management, "_stop") as stop,
                    self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
                ):
                    application.app_update_review_spec(paths, spec, expected_update=expected)
                verify.assert_not_called()
                stop.assert_not_called()
                self.assertEqual(load(paths), old)
                self.assertFalse(paths.state.exists())
            with (
                patch.object(DesktopSelection, "verify_release"),
                patch.object(management, "_stop"),
                patch.object(application, "stop_foreground"),
                patch.object(application, "select_core_storage") as storage,
            ):
                reviewed = application.app_update_review_spec(paths, spec, expected_update=expected)
            self.assertTrue(reviewed.storage_setup)
            self.assertEqual(load(paths), replace(old, spec=spec))
            self.assertEqual(paths.unit.read_bytes(), unit)
            self.assertEqual(runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING)
            storage.assert_not_called()
            with (
                patch.object(DesktopSelection, "verify_release"),
                patch.object(SystemdUserService, "start") as start,
                self.assertRaisesRegex(DesktopServiceError, "update_review_required"),
            ):
                management.start(paths)
            start.assert_not_called()

    def candidate(self):
        paths, old = prepared(self)
        LaunchAgent(paths).publish(old)
        spec = replace(old.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64)
        expected = application.observation(paths, spec)["expected_update"]
        return paths, old, spec, expected

    def hold(self, paths):
        runner.record(paths, "needs_attention", attempts=[], reason=runner.UPDATE_REVIEW_PENDING)

    def test_status_offers_bounded_confirmation_without_selecting_or_opening_storage(self):
        paths, old, spec, expected = self.candidate()
        with (
            patch.object(DesktopSelection, "verify_release") as verify,
            patch.object(application, "select_core_storage") as storage,
            patch.object(management, "_stop") as stop,
        ):
            result = application.observation(paths, spec)
        self.assertEqual(result["state"], "app_update_required")
        self.assertEqual(result["expected_update"], expected)
        self.assertRegex(expected, r"^[0-9a-f]{64}$")
        self.assertEqual(load(paths), old)
        self.assertFalse(paths.state.exists())
        verify.assert_not_called()
        storage.assert_not_called()
        stop.assert_not_called()

    def test_moved_release_catalog_home_or_interpreter_cannot_offer_update(self):
        paths, old, spec, _ = self.candidate()
        variants = (
            replace(spec, shell_archive_path=paths.home / "other.tar.gz"),
            replace(spec, plugin_source_roots=(paths.home / "other-catalog",)),
            replace(spec, app_home=paths.home.parent / "other-home"),
            replace(spec, storage_setup=True),
            replace(spec, rebind_origin=True),
        )
        for changed in variants:
            with self.subTest(changed=changed), self.assertRaises(DesktopServiceError):
                application.observation(paths, changed)
        changed = replace(old, interpreter=paths.home / "other-python")
        write_bytes(paths.selection, json_bytes(changed.payload()), replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "interpreter_changed"):
            application.observation(paths, spec)

    def test_confirmation_is_exact_and_required_before_any_effect(self):
        paths, old, spec, expected = self.candidate()
        for token in (None, "", "not-a-token", "0" * 64):
            with (
                self.subTest(token=token),
                patch.object(DesktopSelection, "verify_release") as verify,
                patch.object(management, "_stop") as stop,
                self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"),
            ):
                application.app_update_review_spec(paths, spec, expected_update=token)
            verify.assert_not_called()
            stop.assert_not_called()
        changed = replace(spec, expected_compatibility_record_sha256="sha256:" + "c" * 64)
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            application.app_update_review_spec(paths, changed, expected_update=expected)
        self.assertEqual(load(paths), old)

    def test_candidate_verification_and_uncertain_settlement_cannot_publish(self):
        paths, old, spec, expected = self.candidate()
        for phase in ("verify", "stop", "foreground"):
            with (
                self.subTest(phase=phase),
                patch.object(
                    DesktopSelection,
                    "verify_release",
                    side_effect=RuntimeError("invalid") if phase == "verify" else None,
                ),
                patch.object(
                    management,
                    "_stop",
                    side_effect=DesktopServiceError("service_stop_unverified")
                    if phase == "stop"
                    else None,
                ) as stop,
                patch.object(
                    application,
                    "stop_foreground",
                    side_effect=DesktopServiceError("service_stop_unverified")
                    if phase == "foreground"
                    else None,
                ),
                self.assertRaises(RuntimeError),
            ):
                application.app_update_review_spec(paths, spec, expected_update=expected)
            self.assertEqual(load(paths), old)
            self.assertFalse(paths.state.exists())
            if phase == "verify":
                stop.assert_not_called()

    def test_changed_files_after_settlement_cannot_publish(self):
        paths, old, spec, expected = self.candidate()
        with (
            patch.object(
                DesktopSelection, "verify_release", side_effect=[None, RuntimeError("changed")]
            ),
            patch.object(management, "_stop"),
            patch.object(application, "stop_foreground"),
            self.assertRaises(RuntimeError),
        ):
            application.app_update_review_spec(paths, spec, expected_update=expected)
        self.assertEqual(load(paths), old)
        self.assertFalse(paths.state.exists())

    def test_changed_registration_during_settlement_cannot_be_overwritten(self):
        paths, old, spec, expected = self.candidate()
        changed = replace(
            old, spec=replace(spec, expected_compatibility_record_sha256="sha256:" + "c" * 64)
        )
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "_stop"),
            patch.object(
                application,
                "stop_foreground",
                side_effect=lambda _: write_bytes(
                    paths.selection, json_bytes(changed.payload()), replace=True
                ),
            ),
            self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"),
        ):
            application.app_update_review_spec(paths, spec, expected_update=expected)
        self.assertEqual(load(paths), changed)

    def test_review_publishes_only_after_verification_settlement_and_durable_hold(self):
        paths, old, spec, expected = self.candidate()
        phases = []
        prior_plist = paths.plist.read_bytes()

        def publish(path, raw, **kwargs):
            self.assertEqual(load(paths), old)
            self.assertEqual(runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING)
            phases.append("publish_held")
            write_bytes(path, raw, **kwargs)

        with (
            patch.object(
                DesktopSelection, "verify_release", side_effect=lambda: phases.append("verify")
            ),
            patch.object(management, "_stop", side_effect=lambda _: phases.append("stop")),
            patch.object(
                application, "stop_foreground", side_effect=lambda _: phases.append("settle")
            ),
            patch.object(application, "write_bytes", side_effect=publish),
            patch.object(application, "select_core_storage") as storage,
        ):
            result = application.app_update_review_spec(paths, spec, expected_update=expected)
        self.assertEqual(phases, ["verify", "stop", "settle", "verify", "publish_held"])
        self.assertEqual(result, replace(spec, storage_setup=True))
        self.assertEqual(load(paths), replace(old, spec=spec))
        self.assertEqual(paths.plist.read_bytes(), prior_plist)
        storage.assert_not_called()
        with self.assertRaises(DesktopServiceError):
            application.app_update_review_spec(paths, spec, expected_update=expected)

    def test_interrupted_publication_keeps_old_selection_held_across_later_login(self):
        paths, old, spec, expected = self.candidate()
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "_stop"),
            patch.object(application, "stop_foreground"),
            patch.object(
                application, "write_bytes", side_effect=OSError("publication interrupted")
            ),
            self.assertRaises(OSError),
        ):
            application.app_update_review_spec(paths, spec, expected_update=expected)
        self.assertEqual(load(paths), old)
        with patch.object(runner, "start_web_shell") as start:
            self.assertEqual(runner.run(paths), 0)
        start.assert_not_called()
        self.assertEqual(runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_ordinary_start_and_open_cannot_clear_update_hold(self):
        paths, old, _, _ = self.candidate()
        self.hold(paths)
        for action in (
            lambda: management.start(paths),
            lambda: application.open_running(paths, old.spec, open_url=Mock()),
        ):
            with (
                patch.object(DesktopSelection, "verify_release"),
                patch.object(application, "running_origin", return_value=None),
                patch.object(LaunchAgent, "start") as start,
                self.assertRaisesRegex(DesktopServiceError, "update_review_required"),
            ):
                action()
            start.assert_not_called()
            self.assertEqual(runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_interrupted_review_status_requires_review_and_does_not_autostart(self):
        paths, old, _, _ = self.candidate()
        self.hold(paths)
        with (
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(application, "running_origin", return_value=None),
            patch.object(application, "select_core_storage") as storage,
        ):
            result = application.observation(paths, old.spec)
        self.assertEqual(result["state"], "update_review_required")
        self.assertTrue(result["start_at_login"])
        storage.assert_not_called()

    def test_resume_requires_valid_storage_and_settlement_before_releasing_hold(self):
        paths, old, _, _ = self.candidate()
        for phase in ("storage", "settle", "success"):
            self.hold(paths)

            def start(*_):
                self.assertEqual(runner.read_state(paths)["state"], "stopped")
                return {"state": "running"}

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
                    side_effect=RuntimeError("uncertain") if phase == "settle" else None,
                ),
                patch.object(management, "_start", side_effect=start) as launch,
            ):
                if phase == "success":
                    self.assertEqual(
                        application.resume_background(paths, old.spec), {"state": "running"}
                    )
                    launch.assert_called_once()
                else:
                    with self.assertRaises(RuntimeError):
                        application.resume_background(paths, old.spec)
                    launch.assert_not_called()
                    self.assertEqual(
                        runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING
                    )

    def test_cli_update_review_uses_explicit_setup_without_global_storage_admission(self):
        paths, _, spec, expected = self.candidate()
        output = io.StringIO()
        with (
            patch.object(command, "paths_for", return_value=paths),
            patch.object(application, "app_spec", return_value=spec),
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "_stop"),
            patch.object(application, "stop_foreground"),
            patch.object(command, "launch_web_shell", return_value=0) as launch,
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "update-review",
                    "--resources",
                    str(paths.home.parent),
                    "--home",
                    str(paths.home),
                    "--expected-update",
                    expected,
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), {"state": "opened"})
        self.assertTrue(launch.call_args.args[0].storage_setup)
        self.assertIsNotNone(launch.call_args.kwargs["setup_launch_sink"])
        self.assertEqual(runner.read_state(paths)["reason"], runner.UPDATE_REVIEW_PENDING)
        storage.assert_not_called()
