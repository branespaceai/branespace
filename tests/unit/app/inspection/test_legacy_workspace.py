import hashlib
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.custody import direct_update
from branespace.app.runtime.desktop import application, management, replacement
from branespace.app.runtime.desktop.files import DesktopServiceError, locked
from branespace.app.runtime.desktop.launchd import LaunchAgent
from branespace.app.runtime.desktop.selection import (
    DesktopSelection,
    ServicePaths,
    load,
    update_only,
)
from branespace.app.runtime.inspection import previous_workspace
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.runtime.web_shell.installed_endpoints import WEB_SHELL_RUNTIME_LOCK_FILENAME
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    persist_installed_runtime_metadata,
)
from branespace.bootstrap.storage.maintenance import capture_settled_binding
from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBindingRegistration,
)


@unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS user")
class LegacyWorkspaceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        user = root / "user"
        user.mkdir(mode=0o700)
        self.paths = ServicePaths(user / ".branespace", user, "darwin")
        initialize_selected_core(self.paths.home)
        self.meta = persist_installed_runtime_metadata(
            self.paths.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        self.old = user / "Applications/Branespace.app/Contents/Resources"
        self.worker = root / "new/Branespace.app"
        self.old.mkdir(parents=True)
        self.worker.mkdir(parents=True)
        self.selected = DesktopSelection(
            self.spec(self.old, "a"), self.meta.installation_id, self.old / "runtime/bin/python3.14"
        )
        self.candidate = self.spec(self.worker / "Contents/Resources", "b")
        (self.paths.home / "config" / WEB_SHELL_RUNTIME_LOCK_FILENAME).touch(mode=0o600)
        self.enterContext(patch("pwd.getpwuid", return_value=SimpleNamespace(pw_dir=str(user))))
        self.enterContext(patch.object(direct_update, "_candidate", return_value=self.worker))
        self.running = self.enterContext(patch.object(management, "_origin", return_value=None))
        self.enterContext(patch.object(LaunchAgent, "registered", return_value=False))
        self.code = self.enterContext(
            patch.object(
                replacement,
                "_verify_legacy_applications",
                return_value=SimpleNamespace(
                    compatibility_sha256=self.selected.spec.expected_compatibility_record_sha256
                ),
            )
        )
        self.binding = capture_settled_binding(self.paths.home)
        self.proof = {
            "selection": self.selected.payload(),
            "origin": self.meta.shell_origin,
            "binding": hashlib.sha256(self.binding.to_bytes()).hexdigest(),
            "pairings": hashlib.sha256(b"paired").hexdigest(),
        }
        self.old_process = self.enterContext(
            patch.object(
                replacement.bundles,
                "run",
                side_effect=lambda *a, **kw: json.dumps(self.proof).encode(),
            )
        )

    def spec(self, resources, marker):
        return WebShellLaunchSpec(
            **{
                name: resources / "release" / file
                for name, file in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256="sha256:" + marker * 64,
            app_home=self.paths.home,
            plugin_source_roots=(resources / "plugins",),
        )

    def inspect(self):
        return direct_update.inspect_update(self.paths, self.candidate)

    def remember(self, digest):
        return replacement.remember_update_workspace(self.paths, self.candidate, expected=digest)

    def test_explicit_native_enrollment_keeps_login_off_and_requires_a_new_update_review(self):
        database = self.paths.home / self.binding.destination
        before = (database.stat().st_ino, database.read_bytes(), self.binding.to_bytes())
        review = self.inspect()
        self.assertEqual(review["state"], "workspace_review_required")
        self.assertFalse(self.paths.directory.exists())
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.remember("0" * 64)
        self.assertFalse(self.paths.update_only.exists())
        self.assertFalse(self.paths.selection.exists())
        self.assertEqual(
            self.remember(review["expected_update"]), {"state": "workspace_remembered"}
        )
        self.assertEqual(load(self.paths), self.selected)
        self.assertTrue(update_only(self.paths, self.selected))
        self.assertFalse(self.paths.plist.exists())
        self.assertFalse(replacement.can_review_legacy_workspace(self.paths))
        self.assertEqual(
            before,
            (
                database.stat().st_ino,
                database.read_bytes(),
                capture_settled_binding(self.paths.home).to_bytes(),
            ),
        )
        normal = SimpleNamespace(digest="f" * 64, plans=[SimpleNamespace(was_running=False)])
        with patch.object(direct_update, "_inspect", return_value=normal) as inspect_release:
            followup = self.inspect()
            self.assertEqual(followup["state"], "update_ready")
            self.assertNotEqual(review["expected_update"], followup["expected_update"])
            self.assertEqual(followup["running_instances"], 0)
            self.assertEqual(len(inspect_release.call_args.args[2].consumers), 1)
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.remember(review["expected_update"])

    def test_interrupted_enrollment_only_completes_the_same_marker_after_a_fresh_review(self):
        digest = self.inspect()["expected_update"]
        with (
            patch.object(replacement, "save", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.remember(digest)
        self.assertTrue(self.paths.update_only.exists())
        self.assertFalse(self.paths.selection.exists())
        correct = self.paths.update_only.read_bytes()
        self.paths.update_only.write_bytes(b"invalid")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            self.inspect()
        self.assertFalse(self.paths.selection.exists())
        self.paths.update_only.write_bytes(correct)
        self.assertEqual(self.inspect()["expected_update"], digest)
        self.remember(digest)
        self.assertEqual(load(self.paths), self.selected)

    def test_changed_authority_or_active_runtime_refuses_without_enrollment(self):
        for bundle in (self.old.parents[1], self.worker):
            with (
                self.subTest(writable_bundle=bundle),
                tempfile.NamedTemporaryFile(dir=bundle) as item,
            ):
                os.fchmod(item.fileno(), 0o666)
                with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
                    self.inspect()
                self.code.assert_not_called()
                self.old_process.assert_not_called()
                self.assertFalse(self.paths.selection.exists())
                self.assertFalse(self.paths.update_only.exists())
        digest = self.inspect()["expected_update"]
        self.proof["pairings"] = hashlib.sha256(b"different").hexdigest()
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.remember(digest)
        self.proof["origin"] = "http://127.0.0.1:49153"
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.inspect()
        self.proof["origin"] = self.meta.shell_origin
        self.running.return_value = self.meta.shell_origin
        with self.assertRaisesRegex(DesktopServiceError, "foreground_runtime_active"):
            self.remember(digest)
        self.running.return_value = None
        with (
            patch.object(LaunchAgent, "registered", return_value=True),
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            self.remember(digest)
        previous_run = self.old_process.side_effect

        def changed_file(*args, **kwargs):
            database = self.paths.home / self.binding.destination
            moved = database.with_name("preserved.sqlite3")
            database.rename(moved)
            database.write_bytes(moved.read_bytes())
            return previous_run(*args, **kwargs)

        self.old_process.side_effect = changed_file
        with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
            self.remember(digest)
        self.old_process.side_effect = previous_run

        def change_bundle_during_review(bundle):
            def observe(*args, **kwargs):
                (bundle / "added-during-review").touch()
                return previous_run(*args, **kwargs)

            return observe

        for bundle in (self.old.parents[1], self.worker):
            with self.subTest(changed_bundle=bundle):
                self.old_process.side_effect = change_bundle_during_review(bundle)
                with self.assertRaisesRegex(DesktopServiceError, "update_selection_changed"):
                    self.inspect()
        self.old_process.side_effect = previous_run
        self.assertFalse(self.paths.update_only.exists())
        self.assertFalse(self.paths.selection.exists())

    def test_only_the_current_accounts_named_default_can_enter_the_legacy_path(self):
        self.assertTrue(replacement.can_review_legacy_workspace(self.paths))
        for paths in (
            replace(self.paths, home=self.paths.user_home / "other"),
            replace(self.paths, user_home=self.paths.user_home.parent),
            replace(self.paths, platform="linux"),
        ):
            with self.subTest(paths=paths):
                self.assertFalse(replacement.can_review_legacy_workspace(paths))
        self.paths.prepare(login=False)
        self.assertEqual(self.inspect()["state"], "workspace_review_required")
        self.assertFalse((self.paths.directory / "runner.lock").exists())
        self.paths.directory.chmod(0o755)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_path"):
            self.inspect()
        self.paths.directory.chmod(0o700)
        moved = self.paths.directory.with_name("preserved")
        self.paths.directory.rename(moved)
        self.paths.directory.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_path"):
            self.inspect()
        self.paths.directory.unlink()
        moved.rename(self.paths.directory)
        with (
            locked(self.paths.directory / "runner.lock"),
            self.assertRaisesRegex(DesktopServiceError, "update_postponed"),
        ):
            self.inspect()
        self.assertFalse(self.paths.selection.exists())
        self.assertFalse(self.paths.update_only.exists())
        with patch("pwd.getpwuid", return_value=SimpleNamespace(pw_dir="/different/account")):
            self.assertFalse(replacement.can_review_legacy_workspace(self.paths))
        with patch.object(os, "geteuid", return_value=0):
            self.assertFalse(replacement.can_review_legacy_workspace(self.paths))
        marker = self.old.parents[2] / ".Branespace.app.branespace-update-pending"
        marker.touch()
        self.assertFalse(replacement.can_review_legacy_workspace(self.paths))

    def test_original_store_must_have_a_committed_active_pairing_at_its_saved_origin(self):
        with (
            patch.object(previous_workspace, "app_spec", return_value=self.selected.spec),
            patch.object(previous_workspace, "select", return_value=self.selected),
        ):
            with self.assertRaisesRegex(ValueError, "active pairing"):
                previous_workspace.observe(self.old, self.paths.home)
            ids = [str(uuid4()) for _ in range(4)]
            for origin in ("http://127.0.0.1:49153", self.meta.shell_origin):
                registration = LocalShellBrowserBindingRegistration(
                    binding_id=ids[0],
                    binding_brane_id=ids[1],
                    installation_id=self.meta.installation_id,
                    shell_origin=origin,
                    credential_schema="shell.browser_binding_credential.ecdsa_p256.v2",
                    public_spki_base64url="A" * 122,
                    registration_request_id=ids[2],
                    registration_grant_id=ids[3],
                )
                with select_core_storage(self.paths.home) as storage:
                    storage.browser_binding_storage().register(
                        registration, active_binding_limit=16
                    )
                if origin != self.meta.shell_origin:
                    with self.assertRaisesRegex(ValueError, "active pairing"):
                        previous_workspace.observe(self.old, self.paths.home)
                    ids = [str(uuid4()) for _ in range(4)]
            result = previous_workspace.observe(self.old, self.paths.home)
            self.assertEqual(result["origin"], self.meta.shell_origin)
            self.assertEqual(
                result["pairings"], hashlib.sha256(json.dumps([ids[0]]).encode()).hexdigest()
            )
            self.assertEqual(result["selection"], self.selected.payload())
            self.assertNotIn(ids[0], json.dumps(result))
