import contextlib
import io
import json
import os
import sys
import time
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from branespace.app.cli.commands.desktop import application as command
from branespace.app.cli.main import main
from branespace.app.runtime.custody import direct_update
from branespace.app.runtime.custody.registration_update import registration_update_pending
from branespace.app.runtime.desktop import application, bundles, management, runner
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import DesktopSelection, load
from branespace.app.runtime.desktop.systemd import SystemdUserService, definition
from branespace.app.runtime.web_shell.control import WebShellControlError
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from tests.unit.app.desktop.fixtures import NormalDirectUpdateFixture, prepared


class DesktopAppUpdateTests(unittest.TestCase):
    def test_package_update_session_uses_the_platform_resources(self):
        import hashlib

        for platform in ("darwin", "linux"):
            paths, selected = prepared(self, platform=platform)
            candidate = paths.user_home / "Candidate.app"
            raw = b"public fixture request"
            digest = hashlib.sha256(raw).hexdigest().encode()
            intent, records, stream = Mock(), (b"public fixture record",), Mock()
            with (
                self.subTest(platform=platform),
                patch.object(direct_update.sys, "platform", platform),
                patch.object(
                    direct_update, "_owner_frame", side_effect=[raw, b"cancel\n" + digest + b"\n"]
                ),
                patch.object(
                    direct_update, "_owner_request", return_value=(paths, intent, records)
                ),
                patch.object(application, "app_spec", return_value=selected.spec) as app_spec,
                patch.object(direct_update, "package_owner_update") as participant,
            ):
                self.assertEqual(direct_update._owner_update_session(stream, candidate), 0)
                app_spec.assert_called_once_with(
                    candidate / "Contents/Resources" if platform == "darwin" else candidate,
                    paths.home,
                )
                participant.assert_called_once_with(paths, selected.spec, intent, records)
                participant.return_value.__enter__.return_value.cancel.assert_called_once_with()

    def test_darwin_owner_peer_requires_exact_kernel_credentials_and_parent(self):
        import socket
        import stat
        import struct

        for size, version, uid, pid in (
            (76, 0, 0, 120),
            (72, 0, 0, 120),
            (76, 1, 0, 120),
            (76, 0, 501, 120),
            (76, 0, 0, 1),
            (76, 0, 0, 119),
        ):
            stream = Mock(family=socket.AF_UNIX, type=socket.SOCK_STREAM)
            stream.getsockopt.side_effect = [
                (struct.pack("=II", version, uid) + bytes(68))[:size],
                struct.pack("=i", pid),
            ]
            metadata = Mock(st_mode=stat.S_IFSOCK, st_dev=1, st_ino=2)
            with (
                self.subTest(size=size, version=version, uid=uid, pid=pid),
                patch.object(direct_update.sys, "platform", "darwin"),
                patch.object(direct_update.os, "getuid", return_value=501),
                patch.object(direct_update.os, "geteuid", return_value=501),
                patch.object(direct_update.os, "getppid", return_value=120),
                patch.object(direct_update.os, "fstat", return_value=metadata),
                patch.object(direct_update.os, "dup", return_value=42),
                patch.object(direct_update.socket, "LOCAL_PEERCRED", 1, create=True),
                patch.object(direct_update.socket, "socket") as factory,
            ):
                factory.return_value.__enter__.return_value = stream
                if (size, version, uid, pid) == (76, 0, 0, 120):
                    with direct_update._package_owner_stream() as actual:
                        self.assertIs(actual, stream)
                else:
                    with (
                        self.assertRaisesRegex(DesktopServiceError, "invalid_application_update"),
                        direct_update._package_owner_stream(),
                    ):
                        self.fail("An invalid peer was admitted")

    def test_package_candidate_preflight_uses_platform_resources_and_retains_exact_inventory(self):
        import hashlib

        from branespace.app.runtime.custody import direct_update, registrations

        for platform in ("darwin", "linux"):
            paths, selected = prepared(self, platform=platform)
            candidate, installed = paths.user_home / "candidate.app", paths.user_home / "old.app"
            shared = registrations.SharedPackageRegistration(installed, paths, selected)
            records = shared._record("active")
            body = str(installed).encode() + b"\n" + records
            raw = b"branespace.package_owner_preflight.v1\n" + body
            snapshot = Mock()
            with (
                self.subTest(platform=platform),
                patch.object(registrations.sys, "platform", platform),
                patch.object(
                    registrations, "_package_owner_records", return_value=(paths, (records,))
                ),
                patch.object(application, "app_spec", return_value=selected.spec) as app_spec,
                patch.object(direct_update, "inspect_package_update") as inspect,
            ):
                inspect.return_value.__enter__.return_value = (snapshot, ())
                self.assertEqual(
                    registrations.inspect_package_owner(candidate, raw, preflight=True),
                    b"1\n" + hashlib.sha256(body).hexdigest().encode() + b"\n",
                )
                app_spec.assert_called_once_with(
                    candidate / "Contents/Resources" if platform == "darwin" else candidate,
                    paths.home,
                )
                self.assertEqual(
                    inspect.call_args.args, (paths, installed, selected.spec, (records,))
                )
                snapshot.require_current.assert_called_once_with()

    def normal_hold(self, paths, selected):
        from uuid import uuid4

        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        write_bytes(
            paths.directory / "registration-update.json",
            json_bytes(
                {
                    "schema": "branespace.desktop_registration_update.v1",
                    "update_id": str(uuid4()),
                    "installation_id": selected.installation_id,
                    "before_sha256": "a" * 64,
                    "after_sha256": "b" * 64,
                    "storage_before_sha256": "c" * 64,
                    "storage_after_sha256": "d" * 64,
                    "was_running": True,
                    "phase": "pending",
                }
            ),
        )
        runner.record(paths, "needs_attention", attempts=[1, 2], reason="backup_failed")

    def test_standalone_reregistration_cannot_replace_a_pending_normal_update(self):
        paths, old, spec, expected = self.candidate()
        self.normal_hold(paths, old)
        original = (paths.selection.read_bytes(), paths.state.read_bytes())
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
            self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
        ):
            application.app_update_review_spec(paths, spec, expected_update=expected)
        stop.assert_not_called()
        foreground.assert_not_called()
        self.assertEqual((paths.selection.read_bytes(), paths.state.read_bytes()), original)

    def test_resume_does_not_stop_foreground_or_reset_state_during_normal_update(self):
        paths, old, _, _ = self.candidate()
        self.normal_hold(paths, old)
        state = paths.state.read_bytes()
        with (
            patch.object(application, "select"),
            patch.object(application, "select_core_storage") as storage,
            patch.object(application, "stop_foreground") as foreground,
            self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
        ):
            application.resume_background(paths, old.spec)
        foreground.assert_not_called()
        storage.assert_not_called()
        self.assertEqual(paths.state.read_bytes(), state)

    def test_ordinary_native_actions_cannot_supersede_pending_update_custody(self):
        from branespace.app.runtime.desktop import replacement

        paths, old, spec, expected = self.candidate()
        self.normal_hold(paths, old)
        original = tuple(path.read_bytes() for path in (paths.selection, paths.state, paths.plist))
        actions = (
            lambda: application.disable_background(paths, old.spec),
            lambda: application.storage_review_spec(paths, old.spec),
            lambda: application.enable_background(paths, old.spec),
            lambda: application.open_running(paths, old.spec, open_url=Mock()),
            lambda: management.remove(paths),
            lambda: management._remove_registration(paths),
            lambda: management.install(paths, old.spec),
            lambda: replacement.inspect(paths, spec),
            lambda: replacement.apply(paths, spec, expected_update=expected),
        )
        with (
            patch.object(management, "select", return_value=old),
            patch.object(management, "save") as save,
            patch.object(management, "manager") as manager,
            patch.object(management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
        ):
            for index, action in enumerate(actions):
                with (
                    self.subTest(action=index),
                    self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
                ):
                    action()
        for effect in (save, manager, stop, foreground):
            effect.assert_not_called()
        self.assertEqual(
            tuple(path.read_bytes() for path in (paths.selection, paths.state, paths.plist)),
            original,
        )

    def test_pending_update_status_does_not_offer_standalone_reregistration(self):
        paths, old, spec, _ = self.candidate()
        self.normal_hold(paths, old)
        with (
            patch.object(
                management,
                "status",
                return_value={
                    "state": "needs_attention",
                    "reason": "update_incomplete",
                    "start_at_login": True,
                },
            ),
            patch.object(application, "_update_selection") as update,
            patch.object(application, "select_core_storage") as storage,
        ):
            result = application.observation(paths, spec)
        self.assertEqual(
            result,
            {
                "state": "needs_attention",
                "reason": "update_incomplete",
                "start_at_login": True,
                "background_registered": True,
            },
        )
        update.assert_not_called()
        storage.assert_not_called()

    def test_backup_and_plugin_schema_preparation_preserve_pending_update_and_state(self):
        from branespace.app.runtime.custody import personal_backup, record_activation
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        paths, old, _, _ = self.candidate()
        self.normal_hold(paths, old)
        state = paths.state.read_bytes()
        with (
            patch.object(personal_backup, "paths_for", return_value=paths),
            patch.object(personal_backup, "selected_core_binding") as storage,
            patch.object(
                personal_backup.personal, "create_personal_backup_under_maintenance"
            ) as capture,
            self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
        ):
            personal_backup.create_backup(home=paths.home, directory=paths.home.parent / "backup")
        storage.assert_not_called()
        capture.assert_not_called()
        with (
            patch.object(record_activation, "select_core_storage") as storage,
            patch.object(record_activation, "_complete") as prepare,
            self.assertRaises(RecordSchemaUnavailable),
        ):
            record_activation._complete_registered(
                paths.home, (), object(), object(), None, paths, old
            )
        storage.assert_not_called()
        prepare.assert_not_called()
        self.assertEqual(paths.state.read_bytes(), state)

    def test_malformed_update_record_cannot_offer_storage_setup(self):
        paths, old, _, _ = self.candidate()
        write_bytes(paths.directory / "registration-update.json", b'{"phase":"done"}')
        with (
            patch.object(management, "stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
            self.assertRaisesRegex(DesktopServiceError, "invalid_update_registration"),
        ):
            application.storage_review_spec(paths, old.spec)
        stop.assert_not_called()
        foreground.assert_not_called()

    def test_missing_registration_cannot_bypass_hold_through_unregistered_maintenance(self):
        from branespace.app.runtime.custody import personal_backup, record_activation
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        paths, old, _, _ = self.candidate()
        self.normal_hold(paths, old)
        paths.selection.unlink()
        with (
            patch.object(personal_backup, "paths_for", return_value=paths),
            patch.object(personal_backup.personal, "create_personal_backup") as capture,
            self.assertRaisesRegex(DesktopServiceError, "update_incomplete"),
        ):
            personal_backup.create_backup(home=paths.home, directory=paths.home.parent / "backup")
        capture.assert_not_called()
        result = Mock(
            failure_code=record_activation.ACTIVATION_RECORD_SCHEMA_REQUIRED, activated=False
        )
        with (
            patch.object(record_activation, "paths_for", return_value=paths),
            patch.object(record_activation, "select_core_storage") as storage,
            patch.object(record_activation, "_complete") as prepare,
            self.assertRaises(RecordSchemaUnavailable),
        ):
            record_activation.complete_record_activation(
                home=paths.home, plugin_source_roots=(), result=result
            )
        storage.assert_not_called()
        prepare.assert_not_called()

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


class WindowsPackagePreflightTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from branespace.app.runtime.custody import direct_update
        from branespace.app.runtime.desktop.selection import ServicePaths
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

        self.update = direct_update
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.paths = ServicePaths(
            self.root / "home", self.root / "user", "win32", self.root / "local"
        )
        self.installed, self.candidate = self.root / "installed", self.root / "candidate"
        self.spec = WebShellLaunchSpec(
            **{
                field: self.candidate / "release" / name
                for field, name in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256="sha256:" + "b" * 64,
            app_home=self.paths.home,
            plugin_source_roots=(self.candidate / "plugins",),
        )
        self.records = (b"closed public record fixture",)
        self.enterContext(patch.object(direct_update.sys, "platform", "win32"))
        self.enterContext(
            patch.object(
                direct_update.os,
                "getuid",
                side_effect=AssertionError("POSIX identity"),
                create=True,
            )
        )
        self.identity = self.enterContext(
            patch.object(direct_update.windows, "user_sid", return_value="S-1-5-21-1-2-3-1001")
        )
        self.inventory = self.enterContext(
            patch.object(direct_update, "registered_package_consumers")
        )
        self.snapshot = self.inventory.return_value.__enter__.return_value
        self.shared = self.enterContext(
            patch(
                "branespace.app.runtime.desktop.inputs_windows.shared_directory", return_value=True
            )
        )
        self.plans = self.enterContext(
            patch.object(direct_update, "_inspect_consumer_plans", return_value=((), ()))
        )
        self.enterContext(patch.object(application, "app_spec", return_value=self.spec))
        self.release = self.enterContext(patch.object(direct_update, "verify_web_shell_release"))

    def inspect(self):
        return self.update.inspect_package_update(
            self.paths,
            self.installed,
            self.spec,
            self.records,
            update_id="12345678-1234-1234-1234-123456789abc",
        )

    def test_windows_uses_native_identity_flat_layout_and_exact_private_inventory(self):
        with self.inspect() as (snapshot, plans):
            self.assertIs(snapshot, self.snapshot)
            self.assertEqual(plans, ((), ()))
            self.snapshot.require_current.assert_called_once_with()
        self.identity.assert_called_once_with()
        self.inventory.assert_called_once_with(self.paths, self.installed, self.records)
        self.shared.assert_called_once_with(self.candidate)
        self.release.assert_called_once()
        self.plans.assert_called_once_with(
            self.spec,
            self.snapshot,
            target=self.installed,
            update_id="12345678-1234-1234-1234-123456789abc",
            replace_unchanged=True,
        )

    def test_nonordinary_identity_never_reads_private_inventory_or_storage(self):
        self.identity.side_effect = DesktopServiceError("desktop_user_required")
        with self.assertRaisesRegex(DesktopServiceError, "desktop_user_required"), self.inspect():
            self.fail("An elevated or impersonated account entered preflight")
        self.inventory.assert_not_called()
        self.release.assert_not_called()
        self.plans.assert_not_called()

    def test_personal_candidate_or_failed_release_cannot_inspect_storage(self):
        self.shared.return_value = False
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"), self.inspect():
            self.fail("A mutable private candidate entered shared update preflight")
        self.plans.assert_not_called()
        self.shared.reset_mock()
        self.release.side_effect = DesktopServiceError("invalid_app_bundle")
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"), self.inspect():
            self.fail("A rejected release entered preflight")
        self.shared.assert_not_called()
        self.plans.assert_not_called()

    def test_candidate_inside_installed_tree_and_changed_inventory_cannot_yield_plans(self):
        self.installed = self.root
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"), self.inspect():
            self.fail("A candidate inside replaced files entered preflight")
        self.plans.assert_not_called()
        self.installed = self.root / "installed"
        self.snapshot.require_current.side_effect = DesktopServiceError("registration_changed")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.inspect():
            self.fail("Changed inventory yielded preparation plans")


class RecordActivationStorageLifetimeTests(unittest.TestCase):
    def test_acknowledged_activation_survives_close_failure_and_primary_failure_survives_too(self):
        from branespace.app.runtime.custody import record_activation

        home, roots, request, binding, custody = object(), (), Mock(), object(), object()
        selected = Mock()
        selected.close.side_effect = RuntimeError("private native cleanup detail")
        outcome = Mock(activated=True)
        with (
            patch.object(record_activation, "selected_core_binding", return_value=binding),
            patch.object(record_activation, "prepare_record_schema_under_maintenance"),
            patch.object(record_activation, "select_core_storage", return_value=selected),
            patch.object(record_activation, "activate_plugin", return_value=outcome) as activate,
            patch.object(record_activation, "report_storage_cleanup_failure") as report,
        ):
            self.assertEqual(
                record_activation._complete(home, roots, request, binding, custody, None),
                (outcome, False),
            )
            self.assertIs(
                activate.call_args.kwargs["storage_provider"],
                selected.conversation_storage.return_value,
            )
            selected.close.assert_called_once()
            report.assert_called_once_with()
            error = ValueError("primary activation failure")
            activate.side_effect = error
            with self.assertRaises(ValueError) as caught:
                record_activation._complete(home, roots, request, binding, custody, None)
            self.assertIs(caught.exception, error)
            self.assertEqual(error.__notes__, ["Selected storage cleanup could not be confirmed."])

    def test_registered_activation_with_unconfirmed_close_keeps_attention_without_restart(self):
        from branespace.app.runtime.custody import record_activation

        paths, selected = prepared(self)
        roots = tuple(root.resolve(strict=True) for root in selected.spec.plugin_source_roots)
        outcome = Mock(activated=True)
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(record_activation.management, "manager", return_value=Mock()),
            patch.object(record_activation.management, "_runner_active", return_value=True),
            patch.object(record_activation.management, "_origin", return_value="http://local"),
            patch.object(record_activation, "_prepare_running"),
            patch.object(record_activation.management, "_stop") as stop,
            patch.object(record_activation.management, "_start") as start,
            patch.object(
                record_activation,
                "personal_storage_maintenance",
                return_value=contextlib.nullcontext(),
            ),
            patch.object(record_activation, "_complete", return_value=(outcome, False)),
        ):
            self.assertIs(
                record_activation._complete_registered(
                    paths.home, roots, object(), object(), None, paths, selected
                ),
                outcome,
            )
            stop.assert_called_once_with(paths)
            start.assert_not_called()
        state = runner.read_state(paths)
        self.assertEqual(
            (state["state"], state["reason"]), ("needs_attention", "plugin_preparation_failed")
        )


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Native POSIX direct update")
class InterruptedUpdateTests(NormalDirectUpdateFixture, unittest.TestCase):
    def repair_after_updater_exit(self, stage):
        from branespace.app.runtime.storage import maintenance

        other = self.start_real_service(with_previous_consumer=True)
        original_state = other.state.read_bytes()
        service_pid = self.service.pid
        original = bundles.fingerprint(self.app)
        process = os.fork()
        if process == 0:
            try:
                owner, operation, run_first = {
                    "before_guard": (direct_update.NativeApplicationGuard, "__enter__", False),
                    "before_receive": (direct_update, "_receive", False),
                    "after_exchange": (bundles, "swap", True),
                    "before_restart": (direct_update, "_restart", False),
                    "after_readiness": (direct_update, "_restart", True),
                    "after_database_commit": (maintenance, "publish_maintained_binding", False),
                    "before_database_commit": (maintenance, "stage_maintenance", True),
                }[stage]
                original_operation = getattr(owner, operation)

                def crash(*args, **kwargs):
                    if run_first:
                        original_operation(*args, **kwargs)
                    os._exit(42)  # Lose all updater descriptors without cleanup.

                with patch.object(owner, operation, side_effect=crash):
                    self.apply()
            except BaseException:
                os._exit(77)
            os._exit(78)
        deadline = time.monotonic() + 40
        while True:
            settled, status = os.waitpid(process, os.WNOHANG)
            if settled:
                self.assertEqual(os.waitstatus_to_exitcode(status), 42)
                break
            if time.monotonic() >= deadline:
                os.kill(process, 15)  # Our still-unreaped fixture process only.
                os.waitpid(process, 0)
                self.fail("Disposable updater did not reach its interruption point")
            time.sleep(0.02)
        self.assertIsNone(self.service.poll())
        if stage in ("before_guard", "before_receive"):
            self.assertEqual(bundles.fingerprint(self.app), original)
        expected = self.inspect()
        if stage == "after_readiness":
            self.assertEqual(expected, {"state": "already_installed"})
        else:
            self.assertEqual(expected["state"], "update_repair_ready")
            self.assertEqual(expected["running_instances"], 1)
            result = self.apply(expected["expected_update"])
            self.assertEqual((result["instances"], result["restarted_instances"]), (2, 1))
        self.assertEqual(
            json.loads((self.root / "resume-process.json").read_text())["pid"], service_pid
        )
        self.assertIsNone(self.service.poll())
        self.assertEqual(management._origin(self.paths), self.metadata.shell_origin)
        self.assertEqual(other.state.read_bytes(), original_state)
        self.assertEqual(capture_settled_binding(other.home).selection_revision, 2)
        for paths in (self.paths, other):
            self.assertFalse(registration_update_pending(paths))

    def test_running_update_recovers_after_controller_exits_before_app_guard(self):
        self.repair_after_updater_exit("before_guard")

    def test_running_update_recovers_before_any_native_handles_were_dispatched(self):
        inspect = direct_update.inspect_native_update_custody
        observations = []

        def not_yet_native(observation):
            observations.append(observation)
            if len(observations) == 1:
                raise WebShellControlError("Native custody response ended early.")
            return inspect(observation)

        with patch.object(
            direct_update, "inspect_native_update_custody", side_effect=not_yet_native
        ):
            self.repair_after_updater_exit("before_receive")
        self.assertGreater(len(observations), 1)

    def test_running_update_recovers_after_controller_exits_after_exchange(self):
        self.repair_after_updater_exit("after_exchange")

    def test_running_update_recovers_after_controller_exits_before_restart(self):
        self.repair_after_updater_exit("before_restart")

    def test_completed_running_update_is_observed_without_another_restart(self):
        self.repair_after_updater_exit("after_readiness")

    def test_running_update_recovers_committed_but_unpublished_database_admission(self):
        self.repair_after_updater_exit("after_database_commit")

    def test_running_update_recovers_before_database_admission_was_committed(self):
        self.repair_after_updater_exit("before_database_commit")
