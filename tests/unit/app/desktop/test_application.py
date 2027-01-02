import contextlib
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from tests.unit.app.desktop.fixtures import prepared


class DesktopApplicationTests(unittest.TestCase):
    def test_refused_foreground_shutdown_is_not_repeated_or_reported_stopped(self):
        paths = SimpleNamespace(home=Path("unused-fixture-home"))
        with (
            patch.object(
                application,
                "request_installed_runtime_control",
                return_value=SimpleNamespace(state="error"),
            ) as request,
            patch.object(application, "wait_for_web_shell_runtime_exit") as settled,
            self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"),
        ):
            application.stop_foreground(paths)
        request.assert_called_once()
        settled.assert_not_called()

    def test_update_control_import_does_not_load_the_http_server(self):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;sys.path.insert(0,sys.argv[1]);"
                "from branespace.app.runtime.custody import direct_update;"
                "assert 'branespace.app.server.application.main' not in sys.modules;"
                "assert not any(name.startswith('branespace.app.server.features.') for name in sys.modules)",
                str(Path(__file__).resolve().parents[4]),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def unregistered(self):
        paths, selected = prepared(self)
        paths.selection.unlink()
        return paths, selected

    def binding(self, paths, selected, **changes):
        metadata = load_installed_runtime_metadata(paths.home)
        return SimpleNamespace(
            **{
                "installation_id": selected.installation_id,
                "shell_origin": metadata.shell_origin,
                "lifecycle_state": "active",
                **changes,
            }
        )

    def test_has_active_browser_binding_checks_exact_origin_without_stopping_or_mutating(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        paths, selected = self.unregistered()
        for bindings, expected in (
            ((), False),
            ((self.binding(paths, selected, lifecycle_state="revoked"),), False),
            ((self.binding(paths, selected, shell_origin="http://127.0.0.1:49200"),), False),
            ((self.binding(paths, selected),), True),
        ):
            store = Mock()
            store.list_for_installation.return_value = bindings
            with (
                self.subTest(expected=expected, count=len(bindings)),
                patch.object(application, "select_core_storage") as storage,
                patch.object(application, "stop_foreground") as stop,
                patch.object(application.management, "install") as install,
            ):
                storage.return_value.__enter__.return_value.browser_binding_storage.return_value = (
                    store
                )
                self.assertIs(
                    application.has_active_browser_binding(paths, selected.spec), expected
                )
                stop.assert_not_called()
                install.assert_not_called()
        with patch.object(
            application, "select_core_storage", side_effect=CoreStorageUnavailable("closed")
        ):
            self.assertFalse(application.has_active_browser_binding(paths, selected.spec))

    def test_interrupted_preparation_verifies_then_settles_before_explicit_install(self):
        paths, selected = prepared(self)
        phases = []
        shared = Mock()
        shared.phase.return_value = "preparing"
        with (
            patch.object(
                application.SharedPackageRegistration, "for_selection", return_value=shared
            ),
            patch.object(
                DesktopSelection, "verify_release", side_effect=lambda: phases.append("verify")
            ),
            patch.object(
                application, "stop_foreground", side_effect=lambda _: phases.append("settle")
            ),
            patch.object(
                application.management, "install", side_effect=lambda p, s: phases.append((p, s))
            ),
        ):
            application.enable_background(paths, selected.spec)
        self.assertEqual(phases, ["verify", "settle", (paths, selected.spec)])

    def test_uncertain_stop_does_not_register_retry_or_restart(self):
        paths, selected = self.unregistered()
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(application, "select_core_storage") as storage,
            patch.object(
                application,
                "stop_foreground",
                side_effect=DesktopServiceError("service_stop_unverified"),
            ) as stop,
            patch.object(application.management, "install") as install,
        ):
            owner = storage.return_value.__enter__.return_value
            owner.browser_binding_storage.return_value.list_for_installation.return_value = (
                self.binding(paths, selected),
            )
            with self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"):
                application.enable_background(paths, selected.spec)
            stop.assert_called_once()
            install.assert_not_called()

    def test_changed_release_is_not_selected_by_opening_a_different_app(self):
        paths, selected = prepared(self)
        changed = replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64)
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            application.open_running(paths, changed, open_url=Mock())

    def test_prepared_open_remembers_only_the_selected_workspace_without_start_at_login(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        paths, selected = self.unregistered()
        initialize_selected_core(paths.home)
        origin = "http://127.0.0.1:49152"
        opener = Mock()

        def ready(home, request):
            self.assertEqual(home, paths.home)
            self.assertEqual(request.operation, "open")
            return SimpleNamespace(state="ok", shell_origin=origin)

        with (
            patch.object(DesktopSelection, "verify_release") as verify,
            patch.object(application, "request_installed_runtime_control", ready),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(
                LaunchAgent, "start", side_effect=AssertionError("unexpected login start")
            ),
        ):
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
            before = (paths.selection.stat().st_ino, paths.update_only.stat().st_ino)
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
            self.assertEqual(
                before, (paths.selection.stat().st_ino, paths.update_only.stat().st_ino)
            )
            self.assertEqual(load(paths), selected)
            self.assertTrue(application.update_only(paths, selected))
            self.assertFalse(application.observation(paths, selected.spec)["start_at_login"])
            self.assertIsNone(application.management.login_selection(paths))
            self.assertFalse(paths.plist.exists())
            self.assertEqual(verify.call_count, 2)
        self.assertEqual([call.args for call in opener.call_args_list], [(origin,), (origin,)])

    def test_cancelled_native_setup_never_enrolls_and_ready_setup_enrolls_before_wait(self):
        from branespace.app.runtime.web_shell import supervisor

        paths, selected = self.unregistered()
        receipt = []
        session = contextlib.nullcontext()
        with patch.object(supervisor, "start_web_shell", return_value=None) as start:
            arguments = dict(
                trusted_launch_sink=lambda _launch: None,
                on_ready=lambda: receipt.append("ready"),
            )
            self.assertEqual(supervisor.launch_web_shell(selected.spec, **arguments), 0)
            self.assertEqual(receipt, [])
            session.wait = lambda: receipt.append("wait") or 0
            start.return_value = session
            self.assertEqual(supervisor.launch_web_shell(selected.spec, **arguments), 0)
            self.assertEqual(receipt, ["ready", "wait"])

    def test_returning_to_uncertain_enrollment_reads_original_ack_without_a_second_write(self):
        from branespace.bootstrap.storage import maintenance

        paths, selected = self.unregistered()
        shared = Mock()
        # The protected actor committed activation before its reply was lost.
        shared.activate.side_effect = DesktopServiceError("service_operation_unverified")
        shared.phase.return_value = "active"
        with (
            patch.object(maintenance, "capture_settled_binding") as binding,
            patch.object(DesktopSelection, "verify_release"),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(
                application.SharedPackageRegistration, "for_selection", return_value=shared
            ),
        ):
            binding.return_value.profile = "personal-core.v1"
            with self.assertRaisesRegex(DesktopServiceError, "service_operation_unverified"):
                application.management.remember(paths, selected.spec)
            self.assertTrue(application.update_only(paths, load(paths)))
            original = paths.selection.read_bytes()
            application.management.remember(paths, selected.spec)
            self.assertEqual(paths.selection.read_bytes(), original)
            shared.prepare.assert_called_once_with()
            shared.activate.assert_called_once_with()
            self.assertFalse(paths.plist.exists())

    def test_busy_or_substituted_selection_never_gains_an_update_role(self):
        from branespace.bootstrap.storage import maintenance

        paths, selected = self.unregistered()
        with (
            patch.object(maintenance, "capture_settled_binding") as binding,
            patch.object(DesktopSelection, "verify_release"),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(
                application.management.SharedPackageRegistration, "for_selection"
            ) as shared,
        ):
            binding.return_value.profile = "personal-core.v1"
            with (
                locked(paths.directory / "operator.lock"),
                self.assertRaisesRegex(DesktopServiceError, "service_busy"),
            ):
                application.management.remember(paths, selected.spec)
            self.assertFalse(paths.update_only.exists())
            write_bytes(paths.update_only, b"wrong installation\n")
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                application.management.remember(paths, selected.spec)
            self.assertFalse(paths.selection.exists())
            self.assertEqual(paths.update_only.read_bytes(), b"wrong installation\n")
            shared.assert_not_called()

    def test_disable_uncertain_shutdown_retains_registration_without_retry(self):
        for stage in ("service", "foreground"):
            paths, selected = prepared(self)
            error = DesktopServiceError("service_stop_unverified")
            with (
                self.subTest(stage=stage),
                patch.object(
                    application.management,
                    "_stop",
                    side_effect=error if stage == "service" else None,
                ) as stop,
                patch.object(
                    application,
                    "stop_foreground",
                    side_effect=error if stage == "foreground" else None,
                ) as foreground,
                patch.object(application.management, "disable_login") as remove,
                self.assertRaisesRegex(DesktopServiceError, "service_stop_unverified"),
            ):
                application.disable_background(paths, selected.spec)
            stop.assert_called_once_with(paths)
            self.assertEqual(foreground.call_count, int(stage == "foreground"))
            remove.assert_not_called()
            self.assertEqual(load(paths), selected)

    def test_disabled_os_job_still_reports_saved_registration_for_removal(self):
        paths, selected = prepared(self)
        with (
            patch.object(
                application.management,
                "status",
                return_value={"state": "stopped", "reason": "", "start_at_login": False},
            ),
            patch.object(application, "running_origin", return_value=None),
        ):
            value = application.observation(paths, selected.spec)
        self.assertFalse(value["start_at_login"])
        self.assertTrue(value["background_registered"])

    def test_open_registered_instance_only_opens_stable_origin(self):
        paths, selected = prepared(self)
        opener = Mock()
        with patch.object(
            application.management, "start", return_value={"origin": "http://127.0.0.1:49152"}
        ):
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
        opener.assert_called_once_with("http://127.0.0.1:49152")

    def test_windows_version_is_checked_before_first_setup_without_creating_a_home(self):
        from branespace.app.runtime.web_shell import installed_core, runtime_support
        from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
            windows_edge_profile,
        )

        paths, selected = self.unregistered()
        paths = ServicePaths(paths.home.parent / "fresh", paths.user_home)
        profile = windows_edge_profile()
        profile["operating_system"].update(
            kind="client", versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"}
        )
        raw = installed_core.canonical_json_bytes(
            {
                "schema_id": "branespace.web_shell_compatibility.v2",
                "envelope": {"support_profile": profile},
            }
        )
        record = paths.home.parent / "windows-test.json"
        record.write_bytes(raw)
        spec = replace(
            selected.spec,
            app_home=paths.home,
            compatibility_record_path=record,
            expected_compatibility_record_sha256=installed_core.sha256(raw),
        )
        host = runtime_support.RuntimeHost(
            "windows", "10.0.19045.6466", "AMD64", "CPython", "3.14.8", windows_kind="client"
        )
        with (
            patch.object(application, "sys", SimpleNamespace(platform="win32")),
            patch.object(runtime_support, "current_host", return_value=host) as current,
        ):
            self.assertEqual(application.observation(paths, spec)["reason"], "setup_host")
            current.return_value = replace(host, os_version="10.0.22631")
            self.assertEqual(application.observation(paths, spec)["state"], "setup_required")
            record.write_bytes(b"{}")
            self.assertEqual(application.observation(paths, spec)["reason"], "setup_release")
        self.assertFalse(paths.home.exists())

    def test_registered_finish_is_an_explicit_retry_without_reopening_storage(self):
        paths, selected = prepared(self)
        with (
            patch.object(
                application.management, "start", return_value={"state": "running"}
            ) as start,
            patch.object(application, "select_core_storage") as storage,
            patch.object(application, "stop_foreground") as stop,
        ):
            self.assertEqual(
                application.enable_background(paths, selected.spec), {"state": "running"}
            )
        start.assert_called_once_with(paths)
        storage.assert_not_called()
        stop.assert_not_called()


class LinuxApplicationUpdateTests(unittest.TestCase):
    def setUp(self):
        import os
        import pwd
        import stat

        from branespace.app.runtime.inspection import application_updates

        self.os = os
        self.resources = Path("/opt/branespace")
        self.selection = {
            "status": "selected",
            "configuration_sha256": "sha256:" + "c" * 64,
            "distribution": {"platform": "linux", "installation_owner": "apt"},
            "candidate": {
                "package_version": "1.2.0~rc1-2",
                "compatibility_sha256": "sha256:" + "a" * 64,
                "delivery": {"sha256": "sha256:" + "b" * 64, "path": "/unused"},
            },
        }
        self.enterContext(patch.object(application.sys, "platform", "linux"))
        self.enterContext(patch.object(os, "getuid", return_value=1234))
        self.enterContext(
            patch.object(pwd, "getpwuid", return_value=SimpleNamespace(pw_dir="/actual-user"))
        )
        self.enterContext(patch.object(application.inputs, "directory"))
        self.metadata = self.enterContext(
            patch.object(
                Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG | 0o755, st_uid=0)
            )
        )
        self.enterContext(
            patch.object(
                Path,
                "read_text",
                return_value="7 (desktop (name)) " + " ".join(["S"] + ["0"] * 18 + ["98765"]),
            )
        )
        self.select = self.enterContext(
            patch.object(application_updates, "select_update", return_value=self.selection)
        )
        self.native_popen = subprocess.Popen
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DISPLAY": ":42",
                    "XAUTHORITY": "/actual-user/.Xauthority",
                    "HOME": "/wrong",
                    "LD_PRELOAD": "/inject.so",
                    "OPENAI_API_KEY": "not-a-secret",
                },
                clear=True,
            )
        )

    def launch(self):
        return application.launch_application_update(self.resources, expected_proposal="d" * 64)

    def test_changed_offer_or_unsupported_owner_never_launches(self):
        for changed in (
            {"status": "failed"},
            {
                **self.selection,
                "distribution": {"platform": "linux", "installation_owner": "direct"},
            },
        ):
            self.select.return_value = changed
            self.assertEqual(self.launch()["status"], "failed")
        self.spawn.assert_not_called()

    def test_missing_display_root_invocation_or_spawn_error_never_claims_launch(self):
        with patch.dict(self.os.environ, {}, clear=True):
            self.assertEqual(self.launch()["status"], "failed")
        with patch.object(self.os, "getuid", return_value=0):
            self.assertEqual(self.launch()["status"], "failed")
        self.spawn.assert_not_called()
        self.spawn.side_effect = OSError("disposable launch failure")
        self.assertEqual(self.launch()["status"], "failed")
        self.spawn.assert_called_once()
