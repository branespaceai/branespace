import contextlib
import io
import json
import plistlib
import shutil
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.cli.main import main
from branespace.app.runtime.desktop import application, bundles, management, replacement, runner
from branespace.app.runtime.desktop.files import DesktopServiceError, json_bytes, write_bytes
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import ServicePaths, load
from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
from tests.unit.app.desktop.fixtures import prepared


class AppReplacementTests(unittest.TestCase):
    def setUp(self):
        self.paths, original = prepared(self)
        self.target = replacement.destination(self.paths)
        self.target.parent.mkdir(mode=0o700)
        self.source = self.paths.user_home / "Candidate.app"
        self._bundle(self.target, "a")
        self._bundle(self.source, "b")
        self.old_spec = self._spec(original.spec, self.target, "a")
        self.spec = self._spec(original.spec, self.source, "b")
        self.selected = replace(
            original,
            spec=self.old_spec,
            interpreter=self.target / "Contents/Resources/runtime/bin/python3.14",
        )
        write_bytes(self.paths.selection, json_bytes(self.selected.payload()), replace=True)
        LaunchAgent(self.paths).publish(self.selected)
        self.verify = self.enterContext(patch.object(bundles, "verify"))
        self.copy = self.enterContext(
            patch.object(
                bundles,
                "copy",
                side_effect=lambda source, target, **_kw: shutil.copytree(source, target),
            )
        )
        self.stop = self.enterContext(patch.object(management, "_stop"))
        self.foreground = self.enterContext(patch.object(application, "stop_foreground"))
        self.unused = self.enterContext(patch.object(bundles, "require_unused"))
        self.swap = self.enterContext(patch.object(bundles, "swap", side_effect=self.exchange))

    @staticmethod
    def _bundle(root, marker):
        resources = root / "Contents/Resources"
        resources.mkdir(parents=True, mode=0o700)
        native = root / "Contents/MacOS/BranespaceCLI"
        native.parent.mkdir(mode=0o700)
        # Inert native-entry metadata for unit publication; never executed.
        # Actual compiled image custody is exercised by native guard tests.
        native.write_bytes(bytes.fromhex("cffaedfe"))
        native.chmod(0o700)
        (root / "Contents/Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "ai.branespace.desktop",
                    "CFBundleExecutable": "Branespace",
                    "CFBundlePackageType": "APPL",
                }
            )
        )
        manifest = resources / "desktop.json"
        manifest.write_bytes(
            json_bytes(
                {
                    "schema": application.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + marker * 64,
                }
            )
        )
        manifest.chmod(0o600)
        (resources / "content").write_text(marker)

    @staticmethod
    def _spec(spec, app, marker):
        resources = app / "Contents/Resources"
        return replace(
            spec,
            **{
                key: resources / "release" / name for key, name in application.RELEASE_FILES.items()
            },
            plugin_source_roots=(resources / "plugins",),
            expected_compatibility_record_sha256="sha256:" + marker * 64,
        )

    @staticmethod
    def exchange(target, staged):
        # Model a completed exchange. Native atomicity is tested separately on macOS.
        temporary = staged.parent / "exchange"
        target.rename(temporary)
        staged.rename(target)
        temporary.rename(staged)

    def confirm(self):
        return replacement.inspect(self.paths, self.spec)["expected_update"]

    def apply(self, expected=None):
        return replacement.apply(self.paths, self.spec, expected_update=expected or self.confirm())

    def test_inspection_is_inert_and_confirmation_binds_both_bundles_and_registration(self):
        token = self.confirm()
        self.assertEqual(token, self.confirm())
        self.assertFalse(replacement.workspace(self.paths).exists())
        self.stop.assert_not_called()
        self.copy.assert_not_called()
        self.assertEqual(load(self.paths), self.selected)
        (self.source / "Contents/Resources/content").write_text("changed")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply(token)
        self.stop.assert_not_called()

    def test_missing_confirmation_cannot_copy_or_stop(self):
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            replacement.apply(self.paths, self.spec, expected_update=None)
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_native_only_update_with_unchanged_core_release_still_requires_review(self):
        self.spec = replace(self.spec, expected_compatibility_record_sha256="sha256:" + "a" * 64)
        write_bytes(
            self.source / "Contents/Resources/desktop.json",
            json_bytes(
                {
                    "schema": application.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + "a" * 64,
                }
            ),
            replace=True,
        )
        self.assertEqual(self.apply(), {"state": "replaced"})
        self.assertEqual(load(self.paths), self.selected)
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_unregistered_or_unfinished_update_requires_its_existing_workflow(self):
        runner.record(
            self.paths, "needs_attention", attempts=[], reason=runner.UPDATE_REVIEW_PENDING
        )
        with self.assertRaisesRegex(DesktopServiceError, "update_review_required"):
            self.confirm()
        self.paths.selection.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "service_registration_required"):
            self.confirm()
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_success_retains_old_files_and_registration_with_startup_held(self):
        old = bundles.fingerprint(self.target)
        new = bundles.fingerprint(self.source)
        token = self.confirm()

        def exchange_with_custody(target, staged):
            self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
            with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                _acquire_installed_runtime_lock(self.paths.home)
            self.exchange(target, staged)

        self.swap.side_effect = exchange_with_custody
        self.assertEqual(self.apply(token), {"state": "replaced"})
        self.assertEqual(bundles.fingerprint(self.target), new)
        root = replacement.workspace(self.paths)
        receipts = list(root.glob("attempt-*/receipt.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(bundles.fingerprint(receipts[0].parent / "Retained.app"), old)
        self.assertEqual(load(self.paths), self.selected)
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
        self.assertFalse((root / "pending.json").exists())
        self.assertEqual(list((self.paths.home / "data").iterdir()), [])
        self.assertEqual(replacement.inspect(self.paths, self.spec), {"state": "already_installed"})
        self.swap.assert_called_once()

    def test_staged_verification_failure_leaves_running_app_untouched(self):
        token = self.confirm()
        self.verify.side_effect = lambda app, **_kw: (
            (_ for _ in ()).throw(DesktopServiceError("invalid_app_bundle"))
            if app.name == "Retained.app"
            else None
        )
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
            self.apply(token)
        self.stop.assert_not_called()
        self.swap.assert_not_called()
        self.assertFalse((replacement.workspace(self.paths) / "pending.json").exists())

    def test_changed_copy_cannot_gain_the_original_confirmation(self):
        token = self.confirm()

        def changed_copy(source, target, **_kw):
            shutil.copytree(source, target)
            (target / "Contents/Resources/content").write_text("changed during staging")

        self.copy.side_effect = changed_copy
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply(token)
        self.stop.assert_not_called()

    def test_unknown_shutdown_or_remaining_consumers_cannot_replace(self):
        for phase, reason in ((self.stop, "service_stop_unverified"), (self.unused, "app_in_use")):
            with self.subTest(reason=reason):
                phase.side_effect = DesktopServiceError(reason)
                with self.assertRaisesRegex(DesktopServiceError, reason):
                    self.apply()
                phase.side_effect = None
                self.assertEqual(
                    bundles.fingerprint(self.target),
                    json.loads((replacement.workspace(self.paths) / "pending.json").read_text())[
                        "previous"
                    ],
                )
                self.swap.assert_not_called()

    def test_changed_registration_after_shutdown_is_not_overwritten(self):
        def change(_paths):
            payload = self.selected.payload()
            payload["release"]["expected_compatibility_record_sha256"] = "sha256:" + "c" * 64
            write_bytes(self.paths.selection, json_bytes(payload), replace=True)

        self.stop.side_effect = change
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply()
        self.swap.assert_not_called()
        self.assertEqual(
            load(self.paths).spec.expected_compatibility_record_sha256, "sha256:" + "c" * 64
        )

    def test_other_registration_using_this_app_refuses_before_staging(self):
        other = ServicePaths(self.paths.home.parent / "other", self.paths.user_home)
        other.prepare()
        write_bytes(
            other.selection,
            json_bytes(
                replace(
                    self.selected, spec=replace(self.selected.spec, app_home=other.home)
                ).payload()
            ),
        )
        with self.assertRaisesRegex(DesktopServiceError, "replacement_shared_app"):
            self.confirm()
        self.copy.assert_not_called()
        self.stop.assert_not_called()

    def test_interrupted_before_exchange_keeps_old_app_and_resumes_exact_pending_intent(self):
        self.swap.side_effect = DesktopServiceError("replacement_unverified")
        with self.assertRaisesRegex(DesktopServiceError, "replacement_unverified"):
            self.apply()
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)
        shown = replacement.inspect(self.paths, self.spec)
        self.assertEqual(shown["state"], "replacement_ready")
        self.swap.side_effect = self.exchange
        self.assertEqual(self.apply(shown["expected_update"]), {"state": "replaced"})
        self.copy.assert_called_once()

    def test_uncertain_completed_exchange_is_reconciled_without_repeat_or_restart(self):
        def exchange_then_interrupt(target, staged):
            self.exchange(target, staged)
            raise KeyboardInterrupt

        self.swap.side_effect = exchange_then_interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        shown = replacement.inspect(self.paths, self.spec)
        self.assertEqual(shown["state"], "replacement_replaced")
        self.stop.reset_mock()
        self.foreground.reset_mock()
        self.assertEqual(self.apply(shown["expected_update"]), {"state": "replaced"})
        self.stop.assert_not_called()
        self.foreground.assert_not_called()
        self.swap.assert_called_once()
        self.assertEqual(runner.read_state(self.paths)["reason"], runner.UPDATE_REVIEW_PENDING)

    def test_uncertain_retained_bytes_cannot_be_reported_as_completed(self):
        def changed_exchange(target, staged):
            self.exchange(target, staged)
            (staged / "Contents/Resources/content").write_text("changed retained bytes")

        self.swap.side_effect = changed_exchange
        with self.assertRaisesRegex(DesktopServiceError, "replacement_changed"):
            self.apply()
        self.assertTrue((replacement.workspace(self.paths) / "pending.json").exists())
        self.assertFalse(list(replacement.workspace(self.paths).glob("attempt-*/receipt.json")))

    def test_real_cli_routes_replacement_without_storage_initialization_or_private_errors(self):
        output = io.StringIO()
        with (
            patch(
                "branespace.app.cli.commands.desktop.application.paths_for", return_value=self.paths
            ),
            patch.object(application, "app_spec", return_value=self.spec),
            patch("branespace.bootstrap.storage.runtime.personal_storage_runtime") as storage,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(
                main(
                    [
                        "shell",
                        "desktop",
                        "replacement-plan",
                        "--resources",
                        str(self.source / "Contents/Resources"),
                        "--home",
                        str(self.paths.home),
                    ]
                ),
                0,
            )
        storage.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["state"], "replacement_ready")
        output = io.StringIO()
        with (
            patch(
                "branespace.app.cli.commands.desktop.application.paths_for", return_value=self.paths
            ),
            patch.object(application, "app_spec", return_value=self.spec),
            patch.object(replacement, "apply", side_effect=OSError("private-canary")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(
                main(
                    [
                        "shell",
                        "desktop",
                        "replace-app",
                        "--resources",
                        str(self.source / "Contents/Resources"),
                        "--expected-update",
                        "f" * 64,
                    ]
                ),
                1,
            )
        self.assertNotIn("canary", output.getvalue())


if __name__ == "__main__":
    unittest.main()
