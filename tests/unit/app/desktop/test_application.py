import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    json_bytes,
    locked,
    write_bytes,
)
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from tests.unit.app.desktop.fixtures import prepared


class DesktopApplicationTests(unittest.TestCase):
    def test_foreground_shutdown_does_not_require_ready_core_status(self):
        paths = SimpleNamespace(home=Path("unused-fixture-home"))
        with (
            patch.object(
                application,
                "request_installed_runtime_control",
                return_value=SimpleNamespace(state="ok"),
            ) as request,
            patch.object(application, "running_origin") as ready,
            patch.object(application, "wait_for_web_shell_runtime_exit") as settled,
        ):
            application.stop_foreground(paths)
        ready.assert_not_called()
        self.assertEqual(request.call_args.args[1].operation, "shutdown")
        settled.assert_called_once_with(paths.home)

    def test_absent_control_endpoint_still_requires_runtime_settlement(self):
        paths = SimpleNamespace(home=Path("unused-fixture-home"))
        with (
            patch.object(
                application,
                "request_installed_runtime_control",
                side_effect=application.WebShellControlUnavailableError,
            ),
            patch.object(
                application,
                "wait_for_web_shell_runtime_exit",
                side_effect=RuntimeError("not settled"),
            ) as settled,
            self.assertRaisesRegex(RuntimeError, "not settled"),
        ):
            application.stop_foreground(paths)
        settled.assert_called_once_with(paths.home)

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

    def test_finish_requires_committed_matching_binding_before_stopping(self):
        paths, selected = self.unregistered()
        for bindings in (
            (),
            (self.binding(paths, selected, lifecycle_state="revoked"),),
            (self.binding(paths, selected, shell_origin="http://127.0.0.1:49200"),),
            (self.binding(paths, selected, installation_id="other"),),
        ):
            store = Mock()
            store.list_for_installation.return_value = bindings
            with (
                self.subTest(bindings=bindings),
                patch.object(DesktopSelection, "verify_release"),
                patch.object(application, "select_core_storage") as storage,
                patch.object(application, "stop_foreground") as stop,
                patch.object(application.management, "install") as install,
            ):
                storage.return_value.__enter__.return_value.browser_binding_storage.return_value = (
                    store
                )
                with self.assertRaisesRegex(DesktopServiceError, "browser_pairing_required"):
                    application.enable_background(paths, selected.spec)
                stop.assert_not_called()
                install.assert_not_called()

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

    def test_finish_verifies_then_settles_then_registers_the_same_selection(self):
        paths, selected = self.unregistered()
        phases = []
        with (
            patch.object(
                DesktopSelection, "verify_release", side_effect=lambda: phases.append("verify")
            ),
            patch.object(application, "select_core_storage") as storage,
            patch.object(
                application, "stop_foreground", side_effect=lambda _: phases.append("settle")
            ),
            patch.object(
                application.management, "install", side_effect=lambda p, s: phases.append((p, s))
            ),
        ):
            owner = storage.return_value.__enter__.return_value
            owner.browser_binding_storage.return_value.list_for_installation.return_value = (
                self.binding(paths, selected),
            )
            application.enable_background(paths, selected.spec)
        self.assertEqual(phases, ["verify", "settle", (paths, selected.spec)])
        storage.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_unavailable_selected_database_never_stops_or_falls_back(self):
        paths, selected = self.unregistered()
        with (
            patch.object(DesktopSelection, "verify_release"),
            patch.object(
                application, "select_core_storage", side_effect=RuntimeError("unavailable")
            ),
            patch.object(application, "stop_foreground") as stop,
            patch.object(application.management, "install") as install,
        ):
            with self.assertRaises(RuntimeError):
                application.enable_background(paths, selected.spec)
            stop.assert_not_called()
            install.assert_not_called()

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

    def test_disable_settles_both_runtimes_under_custody_then_preserves_home(self):
        paths, selected = prepared(self)
        LaunchAgent(paths).publish(selected)
        sentinel = paths.home / "objects" / "keep"
        sentinel.write_bytes(b"instance data")
        before = {p: p.read_bytes() for p in paths.home.rglob("*") if p.is_file()}
        phases = []
        disable = application.management.disable_login

        def phase(name):
            def run(actual, *args):
                self.assertEqual(actual, paths)
                self.assertTrue(is_locked(paths.directory / "operator.lock"))
                phases.append(name)
                if name == "remove":
                    disable(actual, *args)

            return run

        with (
            patch.object(application.management, "_stop", side_effect=phase("service")),
            patch.object(application, "stop_foreground", side_effect=phase("foreground")),
            patch.object(LaunchAgent, "registered", return_value=False),
            patch.object(application.management, "disable_login", side_effect=phase("remove")),
            patch.object(application, "select_core_storage") as storage,
        ):
            application.disable_background(paths, selected.spec)
        self.assertEqual(phases, ["service", "foreground", "remove"])
        self.assertEqual(load(paths), selected)
        self.assertTrue(application.update_only(paths, selected))
        self.assertFalse(paths.plist.exists())
        self.assertTrue((paths.directory / "operator.lock").exists())
        self.assertEqual({p: p.read_bytes() for p in paths.home.rglob("*") if p.is_file()}, before)
        storage.assert_not_called()

    def test_prepared_open_remembers_only_the_selected_workspace_without_start_at_login(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core

        paths, selected = self.unregistered()
        initialize_selected_core(paths.home)
        origin = "http://127.0.0.1:49152"
        opener = Mock()
        with (
            patch.object(DesktopSelection, "verify_release") as verify,
            patch.object(application, "running_origin", return_value=origin),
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

    def test_managed_or_loaded_workspace_cannot_gain_personal_update_registration(self):
        from branespace.bootstrap.storage import maintenance

        paths, selected = self.unregistered()
        with (
            patch.object(maintenance, "capture_settled_binding") as binding,
            patch.object(DesktopSelection, "verify_release"),
            patch.object(LaunchAgent, "registered", return_value=True),
        ):
            binding.return_value.profile = "managed-model.v1"
            application.management.remember(paths, selected.spec)
            self.assertFalse(paths.selection.exists())
            binding.return_value.profile = "personal-core.v1"
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                application.management.remember(paths, selected.spec)
            self.assertFalse(paths.selection.exists())
            self.assertFalse(paths.update_only.exists())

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

    def test_disable_rechecks_exact_registration_after_acquiring_custody(self):
        paths, selected = prepared(self)
        changed = replace(
            selected,
            spec=replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        )

        @contextlib.contextmanager
        def change_before_lock(path):
            with locked(path):
                write_bytes(paths.selection, json_bytes(changed.payload()), replace=True)
                yield

        with (
            patch.object(application, "locked", side_effect=change_before_lock),
            patch.object(application.management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
            patch.object(application.management, "disable_login") as remove,
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            application.disable_background(paths, selected.spec)
        stop.assert_not_called()
        foreground.assert_not_called()
        remove.assert_not_called()
        self.assertEqual(load(paths), changed)

    def test_disable_without_registration_leaves_foreground_and_home_alone(self):
        paths, selected = self.unregistered()
        with (
            patch.object(application.management, "_stop") as stop,
            patch.object(application, "stop_foreground") as foreground,
        ):
            application.disable_background(paths, selected.spec)
        stop.assert_not_called()
        foreground.assert_not_called()
        self.assertFalse(paths.selection.exists())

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

    def test_status_without_service_never_opens_storage(self):
        paths, selected = self.unregistered()
        with (
            patch.object(application, "running_origin", return_value=None),
            patch.object(application, "select_core_storage") as storage,
        ):
            value = application.observation(paths, selected.spec)
        self.assertEqual(
            value,
            {
                "state": "prepared",
                "reason": "",
                "start_at_login": False,
                "background_registered": False,
            },
        )
        storage.assert_not_called()

    def test_open_registered_instance_only_opens_stable_origin(self):
        paths, selected = prepared(self)
        opener = Mock()
        with patch.object(
            application.management, "start", return_value={"origin": "http://127.0.0.1:49152"}
        ):
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
        opener.assert_called_once_with("http://127.0.0.1:49152")

    def test_only_native_open_delivers_the_pending_update_invitation_to_the_browser(self):
        from branespace.app.services.extensions.management.lifecycle import preparation_claim

        paths, selected = prepared(self)
        opener = Mock()
        origin = "http://127.0.0.1:49152"
        with (
            patch.object(application, "running_origin", return_value=origin),
            patch.object(
                application.management,
                "status",
                return_value={"state": "running", "reason": "", "start_at_login": True},
            ),
            patch.object(DesktopSelection, "verify_release") as verified,
            patch.object(
                preparation_claim, "native_preparation_launch", return_value=object()
            ) as issue,
        ):
            self.assertEqual(application.observation(paths, selected.spec)["state"], "running")
            issue.assert_not_called()
            self.assertTrue(application.open_running(paths, selected.spec, open_url=opener))
        verified.assert_called_once()
        issue.assert_called_once_with(paths.home, shell_origin=origin)
        opener.assert_called_once_with(issue.return_value)

    def test_status_of_absent_or_empty_home_does_not_initialize_it(self):
        paths, selected = self.unregistered()
        fresh = paths.home.parent / "new-instance"
        fresh_paths = ServicePaths(fresh, paths.user_home)
        spec = replace(selected.spec, app_home=fresh)
        for create in (False, True):
            if create:
                fresh.mkdir(mode=0o700)
            with self.subTest(existing=create):
                value = application.observation(fresh_paths, spec)
                self.assertEqual(value["state"], "setup_required")
                self.assertEqual(fresh.exists(), create)
                self.assertFalse((fresh / "config").exists())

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

    def test_app_bundle_rejects_external_virtualenv_and_unknown_manifest_fields(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        runtime = root / "runtime"
        runtime.mkdir()
        payload = {"schema": application.APP_SCHEMA, "compatibility_sha256": "sha256:" + "a" * 64}
        write_bytes(root / "desktop.json", json_bytes(payload))
        with self.assertRaisesRegex(DesktopServiceError, "app_runtime_unavailable"):
            application.app_spec(root, root / "home")
        with (
            patch.object(application.sys, "executable", str(runtime / "bin/python3.14")),
            patch.object(application.sys, "prefix", str(runtime)),
            patch.object(application.sys, "base_prefix", str(runtime)),
            patch.object(application, "catalog_roots", return_value=(root / "plugins",)),
        ):
            spec = application.app_spec(root, root / "home")
            self.assertEqual(spec.app_home, root / "home")
            self.assertEqual(spec.plugin_source_roots, (root / "plugins",))
            self.assertFalse((root / "home").exists())
            long_home = root / ("instance-" + "x" * 90)
            with self.assertRaisesRegex(DesktopServiceError, "instance_path_too_long"):
                application.app_spec(root, long_home)
            self.assertFalse(long_home.exists())
            write_bytes(
                root / "desktop.json", json_bytes({**payload, "execute": "no"}), replace=True
            )
            with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
                application.app_spec(root, root / "home")

    def test_real_cli_reports_closed_failure_without_initializing_storage(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "instance"
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as admission,
            patch.object(application, "app_spec", side_effect=ValueError("secret-canary")),
        ):
            code = main(
                ["shell", "desktop", "status", "--resources", str(root), "--home", str(home)]
            )
        self.assertEqual(code, 1)
        self.assertEqual(
            json.loads(output.getvalue()),
            {"state": "needs_attention", "reason": "operation_failed"},
        )
        admission.assert_not_called()
        self.assertFalse(home.exists())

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

    def test_exact_native_handoff_retains_no_application_lease_or_private_inputs(self):
        for owner in ("apt", "dnf"):
            with self.subTest(owner=owner):
                self.selection["distribution"]["installation_owner"] = owner
                self.assertEqual(self.launch(), {"state": "update_launch", "status": "launched"})
                self.select.assert_called_with(self.resources, expected_proposal="d" * 64)
                args, options = self.spawn.call_args
                self.assertEqual(
                    args[0],
                    [
                        "/usr/bin/xterm",
                        "-hold",
                        "-T",
                        "Branespace Update",
                        "-e",
                        "/usr/bin/pkexec",
                        "/opt/branespace/bin/branespace",
                        "--branespace-reviewed-update",
                        owner,
                        "1.2.0~rc1-2",
                        "b" * 64,
                        "a" * 64,
                        "c" * 64,
                        str(self.os.getpid()),
                        "98765",
                        "v1",
                    ],
                )
                self.assertEqual(
                    options["env"],
                    {
                        "DISPLAY": ":42",
                        "XAUTHORITY": "/actual-user/.Xauthority",
                        "HOME": "/actual-user",
                        "PATH": "/usr/bin:/bin",
                        "LANG": "C.UTF-8",
                    },
                )
                self.assertEqual(options["cwd"], "/")
                for stream in ("stdin", "stdout", "stderr"):
                    self.assertEqual(options[stream], subprocess.DEVNULL)
                self.assertTrue(options["close_fds"])
                self.assertTrue(options["start_new_session"])

    def test_runtime_without_spawn_closefrom_launches_with_no_inherited_descriptors(self):
        portable_os = Mock(wraps=self.os, environ=self.os.environ)
        del portable_os.POSIX_SPAWN_CLOSEFROM
        probe = """
import errno, os, sys
try:
    os.fstat(int(sys.argv[1]))
except OSError as exc:
    assert exc.errno == errno.EBADF
else:
    raise AssertionError("inherited the caller's file descriptor")
assert os.getsid(0) == os.getpid()
assert all(os.path.samestat(os.fstat(fd), os.stat(os.devnull)) for fd in (0, 1, 2))
assert "OPENAI_API_KEY" not in os.environ
"""
        child = None
        with open(self.os.devnull, "rb") as lease:
            self.os.set_inheritable(lease.fileno(), True)

            def start_probe(arguments, **options):
                nonlocal child
                self.assertEqual(arguments[0], "/usr/bin/xterm")
                child = self.native_popen(
                    [sys.executable, "-I", "-S", "-B", "-c", probe, str(lease.fileno())], **options
                )
                return child

            self.spawn.side_effect = start_probe
            with patch.object(application, "os", portable_os):
                self.assertEqual(self.launch(), {"state": "update_launch", "status": "launched"})
            self.assertIsNotNone(child)
            self.assertEqual(child.wait(timeout=10), 0)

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

    def test_unprotected_launcher_or_noninstalled_resources_never_requests_elevation(self):
        self.resources = Path("/home/user/branespace")
        self.assertEqual(self.launch()["status"], "failed")
        self.resources = Path("/opt/branespace")
        self.metadata.return_value.st_uid = 1234
        self.assertEqual(self.launch()["status"], "failed")
        self.select.assert_not_called()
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
