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
                storage.return_value.browser_binding_storage.return_value = store
                with self.assertRaisesRegex(DesktopServiceError, "browser_pairing_required"):
                    application.enable_background(paths, selected.spec)
                stop.assert_not_called()
                install.assert_not_called()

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
            storage.return_value.browser_binding_storage.return_value.list_for_installation.return_value = (
                self.binding(paths, selected),
            )
            application.enable_background(paths, selected.spec)
        self.assertEqual(phases, ["verify", "settle", (paths, selected.spec)])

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
            storage.return_value.browser_binding_storage.return_value.list_for_installation.return_value = (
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
        remove = application.management._remove_registration

        def phase(name):
            def run(actual):
                self.assertEqual(actual, paths)
                self.assertTrue(is_locked(paths.directory / "operator.lock"))
                phases.append(name)
                if name == "remove":
                    remove(actual)

            return run

        with (
            patch.object(application.management, "_stop", side_effect=phase("service")),
            patch.object(application, "stop_foreground", side_effect=phase("foreground")),
            patch.object(
                application.management, "_remove_registration", side_effect=phase("remove")
            ),
            patch.object(application, "select_core_storage") as storage,
        ):
            application.disable_background(paths, selected.spec)
        self.assertEqual(phases, ["service", "foreground", "remove"])
        self.assertFalse(paths.selection.exists())
        self.assertFalse(paths.plist.exists())
        self.assertTrue((paths.directory / "operator.lock").exists())
        self.assertEqual({p: p.read_bytes() for p in paths.home.rglob("*") if p.is_file()}, before)
        storage.assert_not_called()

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
                patch.object(application.management, "_remove_registration") as remove,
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
            patch.object(application.management, "_remove_registration") as remove,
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
