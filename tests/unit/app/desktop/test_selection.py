import os
import plistlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import registration_update, registrations
from branespace.app.runtime.desktop import files as desktop_files
from branespace.app.runtime.desktop import management, runner, selection
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    json_bytes,
    locked,
    read_bytes,
    read_json,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.desktop.launchd import LaunchAgent, definition
from branespace.app.runtime.desktop.selection import load, parse, select
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    replace_installed_runtime_metadata,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from tests.unit.app.desktop.fixtures import (
    NormalUpdateRegistrationFixture,
    RegisteredConsumerInventoryFixture,
    packaged_selection,
    prepared,
    startup_file,
)


class DesktopSelectionTests(unittest.TestCase):
    def test_runtime_spelling_preserves_saved_identity_and_posix_virtualenv(self):
        normal = r"C:\Program Files\Branespace\runtime\python.exe"
        with patch.object(selection.sys, "platform", "win32"):
            self.assertEqual(selection.runtime_path("\\\\?\\" + normal), Path(normal).absolute())
            self.assertEqual(selection.runtime_path(normal), Path(normal).absolute())
            for nonlocal_path in (r"\\server\share\python.exe", r"\\?\UNC\host\share\python.exe"):
                self.assertEqual(
                    selection.runtime_path(nonlocal_path), Path(nonlocal_path).absolute()
                )
        path = Path("/private/tmp/venv/bin/python").absolute()
        with patch.object(selection.sys, "platform", "darwin"):
            self.assertEqual(selection.runtime_path(str(path)), path)

    def test_package_owner_uses_native_account_home_and_platform_registration_path(self):
        import pwd

        for platform in ("linux", "darwin"):
            paths, selected = prepared(self, platform=platform)
            shared = registrations.SharedPackageRegistration(paths.home / "unused", paths, selected)
            raw = shared._record("active")
            with (
                self.subTest(platform=platform),
                patch.object(registrations.sys, "platform", platform),
                patch.object(
                    pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(paths.user_home))
                ),
                patch.dict(os.environ, {"HOME": str(paths.home / "untrusted")}),
            ):
                anchor, records = registrations._package_owner_records(raw)
                self.assertEqual(anchor, paths)
                self.assertEqual(records, (raw,))
                foreign = raw.replace(
                    f"\n{os.getuid()}\n".encode(), f"\n{os.getuid() + 1}\n".encode(), 1
                )
                with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                    registrations._package_owner_records(foreign)

    def test_release_verification_precedes_selection_and_rechecks_identity(self):
        paths, selected = prepared(self)
        with patch("branespace.app.runtime.desktop.selection.verify_web_shell_release") as verify:
            self.assertEqual(select(selected.spec), selected)
            verify.assert_called_once()
        old = load_installed_runtime_metadata(paths.home)
        replace_installed_runtime_metadata(
            paths.home,
            expected=old,
            replacement=InstalledRuntimeMetadata.create(
                shell_port=49152
            ).mark_initial_pairing_issued(),
        )
        with self.assertRaisesRegex(DesktopServiceError, "installation_changed"):
            selected.require_home()

    def test_unpaired_or_setup_selection_is_not_background_authority(self):
        paths, selected = prepared(self)
        with self.assertRaisesRegex(DesktopServiceError, "interactive_setup_required"):
            select(replace(selected.spec, storage_setup=True))
        old = load_installed_runtime_metadata(paths.home)
        replace_installed_runtime_metadata(
            paths.home, expected=old, replacement=old.require_initial_pairing()
        )
        with self.assertRaisesRegex(DesktopServiceError, "interactive_setup_required"):
            selected.require_home()

    def test_unknown_fields_and_relative_or_control_paths_are_rejected(self):
        _paths, selected = prepared(self)
        for value in ("relative", "/tmp/../other", "/tmp/new\nargument"):
            payload = selected.payload()
            payload["release"]["core_wheel_path"] = value
            with self.subTest(value=value), self.assertRaises(DesktopServiceError):
                parse(payload)
        payload = selected.payload()
        payload["command"] = "untrusted"
        with self.assertRaises(DesktopServiceError):
            parse(payload)

    def test_duplicate_json_keys_and_concurrent_operations_are_rejected(self):
        paths, _selected = prepared(self)
        write_bytes(paths.state, b'{"state":"running","state":"stopped"}')
        with self.assertRaises(DesktopServiceError):
            read_json(paths.state)
        lock = paths.directory / "operator.lock"
        with locked(lock):
            self.assertTrue(is_locked(lock))
            with self.assertRaisesRegex(DesktopServiceError, "service_busy"), locked(lock):
                self.fail("Concurrent service mutation admitted")
        self.assertFalse(is_locked(lock))

    @unittest.skipIf(os.name == "nt", "POSIX inode link-count replacement semantics")
    def test_concurrent_atomic_replacement_rechecks_current_target_and_rejects_unsafe_files(self):
        paths, _selected = prepared(self)
        real_open, real_fstat = os.open, os.fstat
        state = paths.state
        temp = paths.directory / "replacement"
        initial = b'{"state":"starting"}\n'
        running = b'{"state":"running"}\n'

        def replace_state(payload=running, mode=0o600):
            with tempfile.NamedTemporaryFile(dir=paths.directory, delete=False) as fresh:
                fresh.write(payload)
                os.fchmod(fresh.fileno(), mode)
            os.replace(fresh.name, state)

        def read_after(mutate, *, repeat=False):
            nonlocal opens
            opens = 0

            def hooked_open(target, *args, **kwargs):
                nonlocal opens
                fd = real_open(target, *args, **kwargs)
                if Path(target) == state:
                    opens += 1
                    if opens == 1 or repeat:
                        try:
                            mutate()
                        except BaseException:
                            os.close(fd)
                            raise
                return fd

            with patch.object(desktop_files.os, "open", side_effect=hooked_open):
                return read_bytes(state)

        opens = 0
        write_bytes(state, b'{"state":"stopped"}\n', replace=True)
        self.assertEqual(read_after(lambda: replace_state(initial)), initial)
        write_bytes(state, initial, replace=True)
        with self.assertRaises(FileNotFoundError):
            read_after(state.unlink)

        def hardlink():
            replace_state()
            os.link(state, temp)

        target = paths.directory / "symlink-target.json"
        write_bytes(target, running)

        def symlink():
            temp.symlink_to(target)
            os.replace(temp, state)

        def fifo():
            os.mkfifo(temp, 0o600)
            os.replace(temp, state)

        for kind, mutate in (
            ("loose", lambda: replace_state(mode=0o644)),
            ("hardlink", hardlink),
            ("symlink", symlink),
            ("fifo", fifo),
            ("oversized", lambda: replace_state(b"x" * (64 * 1024 + 1))),
        ):
            with self.subTest(kind=kind):
                write_bytes(state, initial, replace=True)
                error = (
                    self.assertRaises((OSError, DesktopServiceError))
                    if kind == "symlink"
                    else self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file")
                )
                with error:
                    read_after(mutate)
                if kind == "symlink":
                    self.assertTrue(state.is_symlink())
                state.unlink(missing_ok=True)
                temp.unlink(missing_ok=True)

        def foreign_owner_on_retry(fd):
            info = real_fstat(fd)
            if opens == 2:
                attrs = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
                return SimpleNamespace(**{**attrs, "st_uid": os.getuid() + 1})
            return info

        write_bytes(state, initial, replace=True)
        with (
            patch.object(desktop_files.os, "fstat", side_effect=foreign_owner_on_retry),
            self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"),
        ):
            read_after(replace_state)
        self.assertEqual(opens, 2)

        state.chmod(0o644)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            read_after(state.unlink)
        self.assertEqual(opens, 1)
        write_bytes(state, initial, replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            read_after(lambda: replace_state(f'{{"attempt":{opens}}}\n'.encode()), repeat=True)
        self.assertEqual(opens, desktop_files._REPLACEMENT_READ_ATTEMPTS)

    def test_packaged_login_uses_native_entry_and_missing_files_do_not_block_removal(self):
        paths, selected, executable = packaged_selection(self)
        value = plistlib.loads(definition(paths, selected))
        self.assertEqual(
            value["ProgramArguments"],
            [str(executable), "shell", "service", "run", "--home", str(paths.home)],
        )
        manager = LaunchAgent(paths)
        manager.publish(selected)
        executable.unlink()
        manager.require_definition(selected)
        manager.remove()
        self.assertFalse(paths.plist.exists())
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
            manager.publish(selected)
        self.assertFalse(paths.plist.exists())


@unittest.skipUnless(
    os.name == "posix" and os.getuid() != 0, "Personal native inventory requires an OS user"
)
class RegisteredConsumerInventoryTests(RegisteredConsumerInventoryFixture, unittest.TestCase):
    def _workspace_without_login(self, *others):
        self.enterContext(patch.object(management.SystemdUserService, "require_absent"))
        self.enterContext(patch.object(LaunchAgent, "registered", return_value=False))
        for paths, saved in ((self.paths, self.selection), *others):
            startup_file(paths).unlink()
            write_bytes(paths.update_only, selection.workspace_definition(paths, saved))
        return startup_file(self.paths).parent

    def test_last_workspace_retirement_leaves_another_application_intact(self):
        other, saved = self.add_consumer("another-app", different_app=True)
        self._workspace_without_login((other, saved)).rmdir()
        before = read_bytes(other.selection), read_bytes(other.update_only)
        with self.snapshot() as snapshot:
            snapshot.retire(snapshot.consumers[0])
            snapshot.require_current()
        self.assertEqual((read_bytes(other.selection), read_bytes(other.update_only)), before)

    def test_retirement_rejects_loss_of_observed_startup_directory(self):
        startup = self._workspace_without_login()
        with self.snapshot() as snapshot:
            startup.rmdir()
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot.retire(snapshot.consumers[0])
            self.assertTrue(self.paths.selection.exists())

    def test_orphan_definition_and_missing_definition_are_not_silently_ignored(self):
        contents = self.paths.selection.read_bytes()
        self.paths.selection.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("orphan startup entry was ignored")
        self.paths.selection.write_bytes(contents)
        self.paths.selection.chmod(0o600)
        startup_file(self.paths).unlink()
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("missing startup entry was accepted")

    def test_retargeted_home_identity_invalidates_private_selection(self):
        old = load_installed_runtime_metadata(self.paths.home)
        replace_installed_runtime_metadata(
            self.paths.home, expected=old, replacement=replace(old, installation_id=str(uuid4()))
        )
        with self.assertRaisesRegex(DesktopServiceError, "installation_changed"), self.snapshot():
            self.fail("changed instance identity was accepted")

    def test_busy_instance_operator_releases_the_registration_gate(self):
        with (
            locked(self.paths.directory / "operator.lock"),
            self.assertRaisesRegex(DesktopServiceError, "service_busy"),
            self.snapshot(),
        ):
            self.fail("busy registration was admitted")
        with registration_locked(self.paths.directory.parent):
            pass
        with self.snapshot() as snapshot:
            snapshot.require_current()

    def test_foreign_thread_cannot_reuse_inventory_custody(self):
        with self.snapshot() as snapshot, ThreadPoolExecutor(max_workers=1) as executor:
            self.assertIsInstance(
                executor.submit(snapshot.require_current).exception(timeout=1), DesktopServiceError
            )


class NormalUpdateRegistrationTests(NormalUpdateRegistrationFixture, unittest.TestCase):
    def test_repair_cannot_invent_a_missing_or_different_private_journal(self):
        with self.custody_snapshot() as (snapshot, custody):
            original = snapshot.sha256
            self.publish(snapshot, custody)
        path, journal = self.journal_path, self.journal()
        for changed in (
            None,
            {**journal, "update_id": str(uuid4())},
            {**journal, "was_running": True},
            {**journal, "storage_before_sha256": "f" * 64},
        ):
            with self.subTest(changed=changed):
                if changed is None:
                    path.unlink()
                else:
                    write_bytes(path, json_bytes(changed), replace=True)
                with (
                    self.snapshot() as snapshot,
                    self.assertRaisesRegex(DesktopServiceError, "update_registration_changed"),
                ):
                    registration_update.reconcile_registration_origin(
                        snapshot, (self.plan,), expected_sha256=original
                    )
        write_bytes(path, json_bytes(journal), replace=True)
        with (
            self.snapshot() as snapshot,
            self.assertRaisesRegex(DesktopServiceError, "registration_changed"),
        ):
            registration_update.reconcile_registration_origin(
                snapshot, (self.plan,), expected_sha256="f" * 64
            )

    def test_multiple_saved_consumers_publish_without_releasing_inventory_locks(self):
        other_paths, other = self.add_consumer()
        with self.snapshot() as snapshot:
            digest = snapshot.sha256
            for paths, plan in ((self.paths, self.plan), (other_paths, self.plan_for(other))):
                with personal_storage_maintenance(paths.home) as custody:
                    self.assertEqual(self.publish(snapshot, custody, plan), "selected")
                snapshot.require_current()
            self.assertEqual(snapshot.sha256, digest)
        self.assertEqual(
            load(other_paths).spec.expected_compatibility_record_sha256, "sha256:" + "b" * 64
        )

    def test_registration_cannot_change_home_paths_pairing_or_database(self):
        after = self.plan.after
        storage_after = self.plan.storage_after
        changes = (
            {"after": replace(after, installation_id=str(uuid4()))},
            {"after": replace(after, interpreter=self.paths.home / "python")},
            {"after": replace(after, spec=replace(after.spec, storage_setup=True))},
            {
                "after": replace(
                    after, spec=replace(after.spec, core_wheel_path=self.paths.home / "other")
                )
            },
            {"storage_after": replace(storage_after, destination="another.sqlite3")},
            {"storage_after": replace(storage_after, history_id=str(uuid4()))},
            {"storage_after": replace(storage_after, selection_revision=3)},
            {"was_running": 1},
            {"update_id": "not-an-update"},
        )
        for change in changes:
            with self.subTest(change=tuple(change)), self.assertRaises(DesktopServiceError):
                replace(self.plan, **change)
        self.assertFalse(registration_update.registration_update_pending(self.paths))

    def test_lost_selection_acknowledgement_reconciles_without_rewriting_selection(self):
        original = registrations.write_bytes

        def lost_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("selection fsync acknowledgement lost")

        with self.custody_snapshot() as (snapshot, custody):
            with (
                patch.object(registrations, "write_bytes", side_effect=lost_ack),
                self.assertRaises(OSError),
            ):
                self.publish(snapshot, custody)
            self.assertEqual(self.journal()["phase"], "pending")
            self.assertEqual(load(self.paths), self.plan.after)
            snapshot.require_current()
        with (
            self.custody_snapshot() as (snapshot, custody),
            patch.object(registrations, "write_bytes") as write,
        ):
            self.assertEqual(self.publish(snapshot, custody), "selected")
            write.assert_not_called()

    def test_ordinary_start_and_login_preserve_update_hold_and_existing_state(self):
        runner.record(self.paths, "stopped", attempts=[1, 2])
        state = self.paths.state.read_bytes()
        with self.custody_snapshot() as (snapshot, custody):
            self.publish(snapshot, custody)
        with patch.object(runner, "start_web_shell") as launch:
            self.assertEqual(runner.run(self.paths), 0)
            launch.assert_not_called()
        agent = Mock()
        with self.assertRaisesRegex(DesktopServiceError, "update_incomplete"):
            management._start(self.paths, agent)
        agent.start.assert_not_called()
        with (
            patch.object(management, "manager", return_value=agent),
            patch.object(management, "_runner_active", return_value=False),
        ):
            status = management.status(self.paths)
        self.assertEqual(
            (status["state"], status["reason"]), ("needs_attention", "update_incomplete")
        )
        self.assertEqual(self.paths.state.read_bytes(), state)

    def test_malformed_journal_cannot_be_ignored_by_automatic_or_explicit_start(self):
        write_bytes(self.journal_path, b'{"phase":"done"}')
        with patch.object(runner, "start_web_shell") as launch:
            self.assertEqual(runner.run(self.paths), 0)
            launch.assert_not_called()
        with self.assertRaisesRegex(DesktopServiceError, "invalid_update_registration"):
            management._start(self.paths, Mock())
        self.assertFalse(self.paths.state.exists())


class LinuxRegisteredConsumerInventoryTests(RegisteredConsumerInventoryTests):
    platform = "linux"


class LinuxNormalUpdateRegistrationTests(NormalUpdateRegistrationTests):
    platform = "linux"
