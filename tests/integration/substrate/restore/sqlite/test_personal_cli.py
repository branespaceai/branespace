"""Personal native backup/recovery through the public process entrypoint."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.backups import personal, personal_restore
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from tests.integration.substrate.restore.sqlite import test_personal_backup as backup_tests
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore_tests


@unittest.skipUnless(os.name in {"posix", "nt"}, "personal archive custody requires a native host")
class PersonalBackupCLITests(unittest.TestCase):
    setUp = backup_tests.SQLitePersonalBackupTests.setUp
    artifact = backup_tests.SQLitePersonalBackupTests.artifact
    later_message = restore_tests.SQLitePersonalRestoreTests.later_message

    def cli(self, *arguments, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", "backup", *map(str, arguments)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if expected == 0 else result

    def create(self):
        return self.cli(
            "create",
            "--home",
            self.home,
            "--destination",
            self.directory,
            "--admission-directory",
            self.external,
        )

    def inventory(self):
        return {
            str(path.relative_to(self.directory)): (
                path.stat().st_ino,
                path.stat().st_mtime_ns,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            for path in self.directory.rglob("*")
            if path.is_file()
        }

    def test_public_round_trip_preserves_files_and_identity_with_explicit_review(self):
        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.substrate.objects import ObjectId

        content = b"Synthetic physical file\0" * 70_000
        artifact = self.artifact(content)
        captured = self.create()
        self.assertEqual(captured["status"], "retained")
        self.assertEqual(captured["object_bytes"], len(content))
        self.assertIn("external plugin databases", captured["separate_custody"])
        before = self.inventory()
        verified = self.cli("verify", "--home", self.home, "--snapshot", self.directory)
        self.assertEqual(verified["status"], "verified")
        self.assertEqual(verified["backup_id"], captured["backup_id"])
        self.assertEqual(self.inventory(), before)
        later = self.later_message()
        prepared = self.cli(
            "restore",
            "prepare",
            "--home",
            self.home,
            "--snapshot",
            self.directory,
            "--safety-directory",
            self.root / "safety",
        )
        self.assertEqual(prepared["phase"], "prepared")
        listing = self.cli("restore", "inspect", "--home", self.home)
        self.assertEqual(
            listing["entries"], [{"restore_id": prepared["restore_id"], "phase": "prepared"}]
        )
        common = ("--home", self.home, "--intent", prepared["restore_id"])
        review = self.cli("restore", "inspect", *common, "--limit", 1)
        self.assertTrue(review["admission_matches"])
        self.assertGreater(review["event_count"], 0)
        self.cli("restore", "apply", *common, "--review-digest", "0" * 64, expected=1)
        self.assertEqual(self.cli("restore", "inspect", *common)["phase"], "prepared")
        objects = LocalObjectStore(root=self.home / "objects")
        objects.delete(ObjectId(artifact.content_object_id))
        finished = self.cli("restore", "apply", *common, "--review-digest", review["review_digest"])
        self.assertEqual(finished["phase"], "settled")
        self.assertNotEqual(finished["new_history_id"], captured["history_id"])
        selected = select_core_storage(self.home)
        self.assertEqual(selected.binding.identity.store_id, captured["store_id"])
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))
            self.assertIsNone(session.branes.get_brane(later.message_id))
        self.assertEqual(objects.get(ObjectId(artifact.content_object_id)), content)
        self.assertEqual(self.cli("restore", "reconcile", *common), finished)
        self.cli(
            "restore", "apply", *common, "--review-digest", review["review_digest"], expected=1
        )

    def test_active_instance_blocks_capture_before_publication(self):
        with personal_storage_runtime(self.home):
            result = self.cli(
                "create",
                "--home",
                self.home,
                "--destination",
                self.directory,
                "--admission-directory",
                self.external,
                expected=1,
            )
        self.assertIn("Stop this instance", result.stderr)
        self.assertFalse(self.directory.exists())
        self.assertFalse(self.external.exists())
        self.assertEqual(self.create()["status"], "retained")

    def test_verification_rejects_damaged_archive_without_replacement(self):
        self.create()
        archive = self.directory / "core.dump"
        with archive.open("r+b") as stream:
            stream.write(b"damaged")
        before = self.inventory()
        result = self.cli("verify", "--home", self.home, "--snapshot", self.directory, expected=1)
        self.assertIn("verification failed", result.stderr)
        self.assertEqual(self.inventory(), before)
        selected = select_core_storage(self.home)
        with selected.conversation_storage().session(readonly=True) as session:
            self.assertIsNotNone(session.branes.get_brane(self.message.message_id))

    def test_verification_refuses_another_instance_without_creating_recovery_custody(self):
        self.create()
        other = self.root / "other"
        initialize_selected_core(other)
        before = {path.relative_to(other) for path in other.rglob("*")}
        self.cli("verify", "--home", other, "--snapshot", self.directory, expected=1)
        self.assertEqual({path.relative_to(other) for path in other.rglob("*")}, before)
        select_core_storage(other)

    def test_damaged_retained_review_blocks_verification_and_prepare(self):
        self.create()
        review = next(self.directory.glob("review-*.part"))
        with review.open("r+b") as stream:
            stream.write(b"damaged")
        before = self.inventory()
        self.cli("verify", "--home", self.home, "--snapshot", self.directory, expected=1)
        self.cli(
            "restore",
            "prepare",
            "--home",
            self.home,
            "--snapshot",
            self.directory,
            "--safety-directory",
            self.root / "safety",
            expected=1,
        )
        self.assertFalse((self.root / "safety").exists())
        self.assertEqual(self.inventory(), before)
        self.assertEqual(self.cli("restore", "inspect", "--home", self.home)["total"], 0)
        select_core_storage(self.home)

    def test_reconcile_passes_explicit_native_tool_directory_to_selected_adapter(self):
        directory = self.root / "native-tools"
        with (
            patch.object(
                personal_restore,
                "reconcile_personal_restore",
                side_effect=RuntimeError("Synthetic refusal"),
            ) as reconcile,
            redirect_stderr(io.StringIO()),
            redirect_stdout(io.StringIO()),
        ):
            result = main(
                [
                    "backup",
                    "restore",
                    "reconcile",
                    "--home",
                    str(self.home),
                    "--intent",
                    "fixture",
                    "--native-tool-directory",
                    str(directory),
                ]
            )
        self.assertEqual(result, 1)
        reconcile.assert_called_once_with(
            home=self.home, restore_id="fixture", native_tool_directory=directory
        )

    def test_paged_object_budget_refuses_one_extra_link_before_publication(self):
        from branespace.data_layer.common.runtime import objects as scan
        from branespace.data_layer.sqlite.runtime import objects as sqlite

        self.later_message()
        errors = io.StringIO()
        with (
            patch.object(scan, "_RELATION_PAGE_SIZE", 1),
            patch.object(sqlite, "MAX_OBJECT_REFERENCES", 2),
        ):
            personal.create_personal_backup(
                home=self.home, directory=self.directory, admission_directory=self.external
            )
            self.later_message()
            destination = self.root / "overflow"
            with redirect_stderr(errors):
                result = main(
                    [
                        "backup",
                        "create",
                        "--home",
                        str(self.home),
                        "--destination",
                        str(destination),
                    ]
                )
        self.assertEqual(result, 1)
        self.assertIn("exceeds the backup capacity", errors.getvalue())
        self.assertNotIn(str(self.home), errors.getvalue())
        self.assertFalse((destination / "manifest.json").exists())
        personal_restore.verify_personal_backup(home=self.home, backup_directory=self.directory)

    def test_safety_copy_capacity_refusal_does_not_direct_to_a_missing_attempt(self):
        from branespace.data_layer.sqlite.runtime import objects as sqlite

        self.create()
        self.later_message()
        errors = io.StringIO()
        with patch.object(sqlite, "MAX_OBJECT_REFERENCES", 1), redirect_stderr(errors):
            result = main(
                [
                    "backup",
                    "restore",
                    "prepare",
                    "--home",
                    str(self.home),
                    "--snapshot",
                    str(self.directory),
                    "--safety-directory",
                    str(self.root / "safety"),
                ]
            )
        self.assertEqual(result, 1)
        self.assertIn("exceeds the backup capacity", errors.getvalue())
        self.assertNotIn("saved attempt", errors.getvalue())
        self.assertEqual(self.cli("restore", "inspect", "--home", self.home)["entries"], [])

    def test_provider_errors_do_not_expose_private_details(self):
        cases = (
            (personal, "create_personal_backup", ("create", "--destination", self.directory)),
            (personal_restore, "verify_personal_backup", ("verify", "--snapshot", self.directory)),
            (
                personal_restore,
                "reconcile_personal_restore",
                ("restore", "reconcile", "--intent", "fixture"),
            ),
        )
        for owner, method, arguments in cases:
            with self.subTest(method=method):
                output, errors = io.StringIO(), io.StringIO()
                with (
                    patch.object(
                        owner, method, side_effect=RuntimeError("synthetic-private-detail")
                    ),
                    redirect_stdout(output),
                    redirect_stderr(errors),
                ):
                    result = main(["backup", *map(str, arguments), "--home", str(self.home)])
                self.assertEqual(result, 1)
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("synthetic-private-detail", errors.getvalue())
                self.assertNotIn("Traceback", errors.getvalue())
                self.assertIn("--native-tool-directory", errors.getvalue())
                self.assertIn("pg_dump and pg_restore 17.11", errors.getvalue())

    def test_backup_help_identifies_first_use_and_strict_native_requirements(self):
        for command in (
            ["create"],
            ["verify"],
            ["restore", "prepare"],
            ["restore", "apply"],
            ["restore", "reconcile"],
        ):
            output = io.StringIO()
            with (
                self.subTest(command=command),
                redirect_stdout(output),
                self.assertRaises(SystemExit) as result,
            ):
                main(["backup", *command, "--help"])
            self.assertEqual(result.exception.code, 0)
            help_text = " ".join(output.getvalue().split())
            self.assertIn("pg_dump and pg_restore 17.11", help_text)
            self.assertIn("without packaging suffixes", help_text)
            if command == ["create"]:
                self.assertIn("outside the home and snapshot", help_text)


@unittest.skipUnless(os.name in {"posix", "nt"}, "installed backup needs native control")
class InstalledBackupCLITests(unittest.TestCase):
    """Real Core, native idle protocol and archive; only the OS manager is replaced."""

    artifact = backup_tests.SQLitePersonalBackupTests.artifact
    verify_completion = backup_tests.SQLitePersonalBackupTests.verify_completion

    def setUp(self):
        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        with patch.object(
            tempfile, "tempdir", "/tmp" if os.name == "posix" else tempfile.gettempdir()
        ):
            backup_tests.SQLitePersonalBackupTests.setUp(self)
        self.sources = CONVERSATION_PLUGIN_SOURCE_ROOT
        user = self.root / "desktop-user"
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import ensure_private_home

            ensure_private_home(user, ())
            self.paths = ServicePaths(self.home, user, "win32", user / "AppData/Local")
        else:
            user.mkdir(mode=0o700)
            self.paths = ServicePaths(self.home, user)
        self.paths.prepare()
        metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        self.selection = DesktopSelection(
            WebShellLaunchSpec(
                compatibility_record_path=user / "release.json",
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                compatibility_lock_path=user / "lock.json",
                shell_archive_path=user / "shell.tar.gz",
                core_wheel_path=user / "core.whl",
                integration_contract_path=user / "contract.md",
                app_home=self.home,
                plugin_source_roots=(self.sources,),
            ),
            metadata.installation_id,
            Path(sys.executable).absolute(),
        )
        save(self.paths, self.selection)
        self.stops = self.starts = 0
        self.after_stop = lambda: None
        self.after_start = lambda: None

    def cli(self, *extra):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(
                [
                    "backup",
                    "create",
                    "--home",
                    str(self.home),
                    "--destination",
                    str(self.directory),
                    *map(str, extra),
                ]
            )
        return code, json.loads(output.getvalue()) if output.getvalue() else None, errors.getvalue()

    @contextmanager
    def installed(self, *, active=True):
        from fastapi.testclient import TestClient

        from branespace.app.runtime.custody import personal_backup
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.selection import DesktopSelection
        from branespace.app.server.application.main import create_server_app
        from tests.integration.onboarding.test_server_update_preparation import (
            ServerUpdatePreparationTests,
        )

        server = ExitStack()
        self.addCleanup(server.close)
        running = active

        def open_core():
            server.enter_context(personal_storage_runtime(self.home, require_existing=True))
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="disposable-backup",
            ):
                app = create_server_app(app_home=self.home, plugin_source_roots=(self.sources,))
            self.client = server.enter_context(
                TestClient(app, headers={"Authorization": "Bearer disposable-backup"})
            )
            server.enter_context(ServerUpdatePreparationTests.native_control(self, self.client))
            self.owner = app.state.update_preparation

        if active:
            open_core()

        def stop(paths):
            nonlocal running
            self.assertEqual(paths, self.paths)
            self.assertEqual(self.client.get("/api/v1/events").status_code, 503)
            self.stops += 1
            server.close()
            running = False
            self.after_stop()

        def start(paths, manager):
            nonlocal running
            self.assertEqual(paths, self.paths)
            self.starts += 1
            self.after_start()
            open_core()
            running = True
            self.assertEqual(self.client.get("/api/v1/events").status_code, 200)

        with (
            patch.object(personal_backup, "paths_for", return_value=self.paths),
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "manager", return_value=Mock()),
            patch.object(management, "_runner_active", side_effect=lambda _: running),
            patch.object(
                management,
                "_origin",
                side_effect=lambda _: "http://127.0.0.1:49152" if running else None,
            ),
            patch.object(management, "_stop", side_effect=stop),
            patch.object(management, "_start", side_effect=start),
        ):
            try:
                yield
            finally:
                server.close()

    def test_idle_service_backup_restarts_and_retains_database_and_files(self):
        from branespace.bootstrap.storage.history import read_history_binding

        content = b"Synthetic installed artifact\0" * 70_000
        self.artifact(content)
        with self.installed():
            code, result, errors = self.cli()
            self.assertEqual(code, 0, errors)
            self.assertEqual(result["service_state"], "running")
            self.assertEqual(self.client.get("/api/v1/events").status_code, 200)
        self.assertEqual((self.stops, self.starts), (1, 1))
        self.assertEqual(result["object_bytes"], len(content))
        manifest = personal_restore.verify_personal_backup(
            home=self.home, backup_directory=self.directory
        )
        self.verify_completion(manifest)
        binding = read_history_binding(self.home, self.selected.binding.identity)
        self.assertEqual(Path(binding.descriptor.directory), self.paths.directory / "recovery")

    def test_busy_instance_postpones_without_stopping_or_creating_archive(self):
        with (
            self.installed(),
            patch.object(self.owner._computer, "has_active_work", return_value=True),
        ):
            code, result, errors = self.cli()
            self.assertEqual(code, 1)
            self.assertIsNone(result)
            self.assertIn("Backup postponed", errors)
            self.assertEqual(self.client.get("/api/v1/events").status_code, 200)
            self.assertEqual((self.stops, self.starts), (0, 0))
            self.assertFalse(self.directory.exists())
            self.assertFalse((self.paths.directory / "recovery").exists())

    def test_stopped_registered_instance_is_not_started(self):
        with self.installed(active=False):
            code, result, errors = self.cli()
        self.assertEqual(code, 0, errors)
        self.assertEqual(result["service_state"], "stopped")
        self.assertEqual((self.stops, self.starts), (0, 0))

    def test_remembered_foreground_workspace_keeps_its_standalone_backup_authority(self):
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.files import write_bytes
        from branespace.app.runtime.desktop.selection import workspace_definition

        write_bytes(self.paths.update_only, workspace_definition(self.paths, self.selection))
        with (
            self.installed(active=False),
            patch.object(management, "require_no_login_definition") as require_absent,
        ):
            code, result, errors = self.cli("--admission-directory", self.external)
        self.assertEqual(code, 0, errors)
        self.assertEqual(result["service_state"], "unregistered")
        require_absent.assert_called_once_with(self.paths, self.selection)
        self.assertEqual((self.stops, self.starts), (0, 0))
        self.assertFalse((self.paths.directory / "recovery").exists())
        self.verify_completion(
            personal_restore.verify_personal_backup(home=self.home, backup_directory=self.directory)
        )

    def test_existing_destination_is_rejected_before_pausing_service(self):
        self.directory.mkdir()
        (self.directory / "retained").write_text("Existing backup")
        with self.installed():
            code, result, errors = self.cli()
            self.assertEqual(self.client.get("/api/v1/events").status_code, 200)
        self.assertEqual(code, 1)
        self.assertIsNone(result)
        self.assertEqual((self.stops, self.starts), (0, 0))
        self.assertEqual((self.directory / "retained").read_text(), "Existing backup")

    def test_failed_restart_retains_confirmed_backup_without_repeating_it(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError
        from branespace.app.runtime.desktop.runner import read_state

        def fail():
            raise DesktopServiceError("service_start_unverified")

        self.after_start = fail
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "retained")
        self.assertEqual(result["service_state"], "needs_attention")
        self.assertIn("Backup completed", errors)
        self.assertEqual((self.stops, self.starts), (1, 1))
        self.assertEqual(read_state(self.paths)["reason"], "backup_restart_required")
        manifest = personal_restore.verify_personal_backup(
            home=self.home, backup_directory=self.directory
        )
        self.assertEqual(result["backup_id"], manifest.backup_id)

    def test_changed_registration_after_stop_never_captures_or_restarts(self):
        from dataclasses import replace

        from branespace.app.runtime.desktop.runner import read_state
        from branespace.app.runtime.desktop.selection import save

        self.after_stop = lambda: save(
            self.paths,
            replace(
                self.selection,
                spec=replace(
                    self.selection.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            ),
        )
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertIsNone(result)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertFalse(self.directory.exists())
        self.assertEqual(read_state(self.paths)["reason"], "backup_failed")

    def test_uncertain_stop_never_captures_or_retries(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError

        def fail():
            raise DesktopServiceError("service_stop_unverified")

        self.after_stop = fail
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertIsNone(result)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertFalse(self.directory.exists())

    def test_another_runtime_blocks_capture_after_stop(self):
        other = ExitStack()
        self.addCleanup(other.close)
        self.after_stop = lambda: other.enter_context(personal_storage_runtime(self.home))
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertIsNone(result)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertFalse(self.directory.exists())

    def test_existing_recovery_custody_is_preserved(self):
        from branespace.bootstrap.storage.history import read_history_binding

        personal.create_personal_backup(
            home=self.home, directory=self.root / "first", admission_directory=self.external
        )
        before = read_history_binding(self.home, self.selected.binding.identity)
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 0, errors)
        self.assertEqual(result["service_state"], "running")
        self.assertEqual(read_history_binding(self.home, self.selected.binding.identity), before)
        self.assertFalse((self.paths.directory / "recovery").exists())

    def test_failed_capture_never_reports_completion_or_restarts(self):
        from branespace.app.runtime.desktop.runner import read_state

        with (
            self.installed(),
            patch.object(
                personal,
                "create_personal_backup_under_maintenance",
                side_effect=RuntimeError("synthetic-private-provider-detail"),
            ) as capture,
        ):
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertIsNone(result)
        self.assertIn("installed service may need attention", errors)
        self.assertNotIn("synthetic-private-provider-detail", errors)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(read_state(self.paths)["reason"], "backup_failed")

    def test_native_capture_interruption_records_attention_without_claiming_shutdown(self):
        import signal

        from branespace.app.cli.commands.desktop import application as command
        from branespace.app.runtime.desktop.runner import read_state

        previous = signal.getsignal(signal.SIGTERM)
        output = io.StringIO()

        def interrupt(**_arguments):
            signal.raise_signal(signal.SIGTERM)

        with (
            self.installed(),
            patch.object(command, "paths_for", return_value=self.paths),
            patch.object(command.application, "app_spec", return_value=self.selection.spec),
            patch.object(
                personal, "create_personal_backup_under_maintenance", side_effect=interrupt
            ) as capture,
            redirect_stdout(output),
        ):
            code = main(
                [
                    "shell",
                    "desktop",
                    "backup",
                    "--resources",
                    str(self.root),
                    "--home",
                    str(self.home),
                    "--destination",
                    str(self.directory),
                ]
            )
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)
        self.assertEqual(code, 1)
        self.assertEqual(
            json.loads(output.getvalue()), {"state": "needs_attention", "reason": "backup_failed"}
        )
        self.assertEqual((self.stops, self.starts, capture.call_count), (1, 0, 1))
        self.assertEqual(read_state(self.paths)["reason"], "backup_failed")
        self.assertFalse(self.directory.exists())

    def test_interrupted_restart_preserves_the_confirmed_backup(self):
        from branespace.app.runtime.desktop.runner import read_state

        def interrupt():
            raise KeyboardInterrupt

        self.after_start = interrupt
        with self.installed():
            code, result, errors = self.cli()
        self.assertEqual(code, 1)
        self.assertEqual(result["status"], "retained")
        self.assertEqual(result["service_state"], "needs_attention")
        self.assertIn("Backup completed", errors)
        self.assertEqual((self.stops, self.starts), (1, 1))
        self.assertEqual(read_state(self.paths)["reason"], "backup_restart_required")
        manifest = personal_restore.verify_personal_backup(
            home=self.home, backup_directory=self.directory
        )
        self.assertEqual(result["backup_id"], manifest.backup_id)

    def test_native_app_requires_its_exact_registered_release(self):
        from dataclasses import replace

        from branespace.app.runtime.custody.personal_backup import create_backup
        from branespace.app.runtime.desktop.files import DesktopServiceError

        with self.installed(), self.assertRaises(DesktopServiceError):
            create_backup(
                home=self.home,
                directory=self.directory,
                expected_spec=replace(
                    self.selection.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            )
        self.assertEqual((self.stops, self.starts), (0, 0))
        self.assertFalse(self.directory.exists())


if __name__ == "__main__":
    unittest.main()
