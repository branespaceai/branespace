import json
import os
import plistlib
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.custody import registration_update, registrations
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    is_locked,
    locked,
    read_bytes,
    read_json,
    write_bytes,
)
from branespace.app.runtime.desktop.launchd import definition
from branespace.app.runtime.desktop.selection import load, parse, save, select
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
    replace_installed_runtime_metadata,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from tests.unit.app.desktop.fixtures import prepared


class DesktopSelectionTests(unittest.TestCase):
    def test_runtime_spelling_preserves_saved_identity_and_posix_virtualenv(self):
        from pathlib import Path

        from branespace.app.runtime.desktop import selection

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
        from types import SimpleNamespace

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

    def test_selection_is_exact_and_never_overwrites_a_different_release(self):
        paths, selected = prepared(self)
        self.assertEqual(load(paths), selected)
        save(paths, selected)
        changed = replace(
            selected, spec=replace(selected.spec, core_wheel_path=paths.home / "other.whl")
        )
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
            save(paths, changed)
        self.assertEqual(load(paths), selected)
        self.assertEqual(paths.selection.stat().st_mode & 0o777, 0o600)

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

    def test_private_files_reject_symlinks_hardlinks_and_loose_permissions(self):
        paths, _selected = prepared(self)
        alias = paths.directory / "alias"
        alias.symlink_to(paths.selection)
        with self.assertRaises((OSError, DesktopServiceError)):
            read_bytes(alias)
        alias.unlink()
        os.link(paths.selection, alias)
        with self.assertRaises(DesktopServiceError):
            read_bytes(paths.selection)
        alias.unlink()
        paths.selection.chmod(0o644)
        with self.assertRaises(DesktopServiceError):
            read_bytes(paths.selection)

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

    def test_nonregular_and_oversized_files_fail_without_blocking_or_publication(self):
        paths, _selected = prepared(self)
        fifo = paths.directory / "pipe"
        os.mkfifo(fifo, 0o600)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            read_bytes(fifo)
        with self.assertRaisesRegex(DesktopServiceError, "invalid_service_file"):
            write_bytes(paths.state, b"x" * (64 * 1024 + 1))
        self.assertFalse(paths.state.exists())

    @unittest.skipIf(os.name == "nt", "POSIX no-clobber publication")
    def test_create_durably_publishes_one_link_before_directory_sync(self):
        import stat

        paths, _selected = prepared(self)
        target = paths.directory / "new-registration"
        directory_syncs = []
        real_fsync = os.fsync

        def observe_sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directory_syncs.append((target.stat().st_nlink, target.read_bytes()))
            return real_fsync(fd)

        with patch.object(os, "fsync", side_effect=observe_sync):
            write_bytes(target, b"registration")
        self.assertEqual(directory_syncs, [(1, b"registration")])

    @unittest.skipIf(os.name == "nt", "POSIX inode link-count replacement semantics")
    def test_concurrent_atomic_replacement_rechecks_current_target_and_rejects_unsafe_files(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from branespace.app.runtime.desktop import files as desktop_files

        paths, _selected = prepared(self)
        real_open = os.open
        real_fstat = os.fstat

        def run_with_post_open_mutation(mutate, *, fstat_override=None):
            triggered = False

            def hooked_open(target, *args, **kwargs):
                nonlocal triggered
                fd = real_open(target, *args, **kwargs)
                if Path(target) == paths.state and not triggered:
                    triggered = True
                    mutate()
                return fd

            with ExitStack() as stack:
                stack.enter_context(patch.object(desktop_files.os, "open", side_effect=hooked_open))
                if fstat_override is not None:
                    stack.enter_context(
                        patch.object(desktop_files.os, "fstat", side_effect=fstat_override)
                    )
                return read_bytes(paths.state)

        from contextlib import ExitStack

        def publish_private_replacement(payload: bytes, *, mode: int = 0o600) -> Path:
            fd, temp_name = tempfile.mkstemp(prefix=".desktop-race-", dir=paths.directory)
            try:
                os.write(fd, payload)
                os.fchmod(fd, mode)
            finally:
                os.close(fd)
            os.replace(temp_name, paths.state)
            return paths.state

        # 1. Valid atomic os.replace between os.open and os.fstat returns fresh bytes.
        write_bytes(paths.state, b'{"state":"stopped"}\n', replace=True)
        observed = run_with_post_open_mutation(
            lambda: publish_private_replacement(b'{"state":"starting"}\n')
        )
        self.assertEqual(observed, b'{"state":"starting"}\n')

        # 2. Concurrent unlink between os.open and os.fstat surfaces FileNotFoundError.
        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        with self.assertRaises(FileNotFoundError):
            run_with_post_open_mutation(lambda: paths.state.unlink())

        # 3. Replacement with loose permissions (0o644) is re-verified and rejected.
        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            run_with_post_open_mutation(
                lambda: publish_private_replacement(b'{"state":"running"}\n', mode=0o644)
            )
        paths.state.unlink()

        # 4. Replacement with a hardlinked file (st_nlink == 2) is rejected on retry.
        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        hardlink_alias = paths.directory / "state-alias.json"

        def replace_with_hardlink():
            publish_private_replacement(b'{"state":"running"}\n')
            os.link(paths.state, hardlink_alias)

        try:
            with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
                run_with_post_open_mutation(replace_with_hardlink)
        finally:
            hardlink_alias.unlink(missing_ok=True)
            paths.state.unlink(missing_ok=True)

        # 5. Replacement with a symlink, FIFO, oversized file, or wrong owner is rejected.
        target = paths.directory / "symlink-target.json"
        write_bytes(target, b'{"state":"running"}\n', replace=True)
        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)

        def replace_with_symlink():
            symlink_tmp = paths.directory / ".desktop-symlink"
            symlink_tmp.symlink_to(target)
            os.replace(symlink_tmp, paths.state)

        with self.assertRaises((OSError, DesktopServiceError)):
            run_with_post_open_mutation(replace_with_symlink)
        paths.state.unlink(missing_ok=True)
        target.unlink(missing_ok=True)

        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)

        def replace_with_fifo():
            fifo_tmp = paths.directory / ".desktop-fifo"
            os.mkfifo(fifo_tmp, 0o600)
            os.replace(fifo_tmp, paths.state)

        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            run_with_post_open_mutation(replace_with_fifo)
        paths.state.unlink(missing_ok=True)

        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            run_with_post_open_mutation(lambda: publish_private_replacement(b"x" * (64 * 1024 + 1)))
        paths.state.unlink(missing_ok=True)

        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        attempt_calls = 0

        def foreign_owner_on_retry(fd):
            nonlocal attempt_calls
            attempt_calls += 1
            st = real_fstat(fd)
            if attempt_calls == 2:
                return SimpleNamespace(
                    **{
                        **{k: getattr(st, k) for k in dir(st) if k.startswith("st_")},
                        "st_uid": os.getuid() + 1,
                    }
                )
            return st

        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            run_with_post_open_mutation(
                lambda: publish_private_replacement(b'{"state":"running"}\n'),
                fstat_override=foreign_owner_on_retry,
            )

        # 6. An already-unsafe file (0o644) unlinked before fstat fails immediately without retry.
        paths.state.chmod(0o644)
        open_count = 0

        def count_and_unlink(target, *args, **kwargs):
            nonlocal open_count
            fd = real_open(target, *args, **kwargs)
            if Path(target) == paths.state:
                open_count += 1
                paths.state.unlink(missing_ok=True)
            return fd

        with (
            patch.object(desktop_files.os, "open", side_effect=count_and_unlink),
            self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"),
        ):
            read_bytes(paths.state)
        self.assertEqual(open_count, 1)

        # 7. Persistent st_nlink == 0 churn across bounded attempts fails closed.
        write_bytes(paths.state, b'{"state":"starting"}\n', replace=True)
        churn_opens = 0

        def continuous_replacement(target, *args, **kwargs):
            nonlocal churn_opens
            fd = real_open(target, *args, **kwargs)
            if Path(target) == paths.state:
                churn_opens += 1
                publish_private_replacement(f'{{"attempt":{churn_opens}}}\n'.encode())
            return fd

        with (
            patch.object(desktop_files.os, "open", side_effect=continuous_replacement),
            self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"),
        ):
            read_bytes(paths.state)
        self.assertEqual(churn_opens, desktop_files._REPLACEMENT_READ_ATTEMPTS)

    def test_launch_agent_owns_no_browser_or_system_authority(self):
        paths, selected = prepared(self)
        value = plistlib.loads(definition(paths, selected))
        self.assertEqual(value["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(value["ExitTimeOut"], 240)
        self.assertEqual(value["LimitLoadToSessionType"], "Aqua")
        self.assertTrue(value["RunAtLoad"])
        self.assertEqual(
            value["ProgramArguments"][:5],
            [str(selected.interpreter), "-I", "-B", "-m", "branespace"],
        )
        self.assertEqual(value["ProgramArguments"][5:8], ["shell", "service", "run"])
        self.assertNotIn("UserName", value)
        self.assertNotIn("StandardOutPath", value)
        self.assertNotIn("TOKEN", json.dumps(value))

    def packaged_selection(self):
        paths, selected = prepared(self)
        bundle = paths.home.parent / "Branespace with spaces.app"
        resources = bundle / "Contents/Resources"
        executable = bundle / "Contents/MacOS/BranespaceCLI"
        executable.parent.mkdir(parents=True, mode=0o700)
        executable.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(16))
        executable.chmod(0o700)
        selected = replace(
            selected,
            interpreter=resources / "runtime/bin/python3.14",
            spec=replace(
                selected.spec,
                compatibility_record_path=resources / "release/shell-compatibility.json",
            ),
        )
        write_bytes(paths.selection, json.dumps(selected.payload()).encode("utf-8"), replace=True)
        return paths, selected, executable

    def test_packaged_login_uses_native_entry_and_missing_files_do_not_block_removal(self):
        from branespace.app.runtime.desktop.launchd import LaunchAgent

        paths, selected, executable = self.packaged_selection()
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

    def test_packaged_native_entry_has_no_interpreter_fallback(self):
        from branespace.app.runtime.desktop.launchd import LaunchAgent

        for kind in ("script", "symlink", "hardlink", "writable", "nonexecutable", "fifo"):
            with self.subTest(kind=kind):
                paths, selected, executable = self.packaged_selection()
                if kind == "script":
                    executable.write_bytes(b"#!/bin/sh\nexit 0\n")
                elif kind == "symlink":
                    target = executable.with_name("other")
                    executable.rename(target)
                    executable.symlink_to(target.name)
                elif kind == "hardlink":
                    os.link(executable, executable.with_name("alias"))
                elif kind == "writable":
                    executable.chmod(0o722)
                elif kind == "nonexecutable":
                    executable.chmod(0o600)
                else:
                    executable.unlink()
                    os.mkfifo(executable, 0o700)
                with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
                    LaunchAgent(paths).publish(selected)
                self.assertFalse(paths.plist.exists())

    def test_packaged_interpreter_and_release_must_identify_the_same_application(self):
        _paths, selected, executable = self.packaged_selection()
        changed = replace(selected, interpreter=executable.parent.parent / "other/bin/python3.14")
        with self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"):
            definition(_paths, changed)

    def test_packaged_start_rechecks_native_input_before_launchctl(self):
        from branespace.app.runtime.desktop.launchd import LaunchAgent

        paths, selected, executable = self.packaged_selection()
        manager = LaunchAgent(paths)
        manager.publish(selected)
        executable.write_bytes(b"#!/bin/sh\nexit 0\n")
        with (
            patch.object(manager, "command") as command,
            self.assertRaisesRegex(DesktopServiceError, "invalid_app_bundle"),
        ):
            manager.start()
        command.assert_not_called()

    def test_case_variant_app_suffix_cannot_bypass_native_entry(self):
        paths, selected, executable = self.packaged_selection()
        bundle = executable.parents[2]
        renamed = bundle.with_suffix(".APP")
        changed = replace(
            selected,
            interpreter=renamed / selected.interpreter.relative_to(bundle),
            spec=replace(
                selected.spec,
                compatibility_record_path=renamed
                / selected.spec.compatibility_record_path.relative_to(bundle),
            ),
        )
        command = plistlib.loads(definition(paths, changed))["ProgramArguments"]
        self.assertEqual(command[0], str(renamed / "Contents/MacOS/BranespaceCLI"))


def _startup_file(paths):
    return paths.unit if paths.platform == "linux" else paths.plist


def _startup_definition(paths, selected):
    from branespace.app.runtime.desktop import systemd

    return (
        systemd.definition(paths, selected)
        if paths.platform == "linux"
        else definition(paths, selected)
    )


@unittest.skipUnless(
    os.name == "posix" and os.getuid() != 0, "Personal native inventory requires an OS user"
)
class RegisteredConsumerInventoryTests(unittest.TestCase):
    platform = "darwin"

    def setUp(self):
        from branespace.app.runtime.desktop import application
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        self.paths, old = prepared(self, platform=self.platform)
        self.application = self.paths.user_home / "Applications/Branespace.app"
        resources = (
            self.application
            if self.platform == "linux"
            else self.application / "Contents/Resources"
        )
        resources.mkdir(parents=True)
        self.selection = replace(
            old,
            interpreter=resources / "runtime/bin/python3.14",
            spec=replace(
                old.spec,
                **{
                    field: resources / "release" / filename
                    for field, filename in application.RELEASE_FILES.items()
                },
                plugin_source_roots=(resources / "plugins",),
            ),
        )
        write_bytes(self.paths.selection, json_bytes(self.selection.payload()), replace=True)
        write_bytes(_startup_file(self.paths), _startup_definition(self.paths, self.selection))

    def add_consumer(self, name="other", *, different_app=False):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(self.paths.home.parent / name)
        metadata = persist_installed_runtime_metadata(
            home, InstalledRuntimeMetadata.create(shell_port=49153).mark_initial_pairing_issued()
        )
        paths = replace(self.paths, home=home)
        paths.prepare()
        selected = replace(
            self.selection,
            installation_id=metadata.installation_id,
            spec=replace(self.selection.spec, app_home=home),
        )
        if different_app:
            value = selected.payload()
            old = str(self.application)
            new = str(self.application.with_name("Another.app"))
            value["interpreter"] = value["interpreter"].replace(old, new)
            value["release"] = {
                key: (
                    [item.replace(old, new) for item in item_value]
                    if type(item_value) is list
                    else item_value.replace(old, new)
                )
                for key, item_value in value["release"].items()
            }
            from branespace.app.runtime.desktop.selection import parse

            selected = parse(value)
        write_bytes(paths.selection, json_bytes(selected.payload()))
        write_bytes(_startup_file(paths), _startup_definition(paths, selected))
        return paths, selected

    def snapshot(self):
        from branespace.app.runtime.custody.registrations import registered_consumers

        return registered_consumers(self.paths, self.application)

    def test_stopped_and_other_saved_consumers_are_captured_without_opening_database(self):
        from branespace.app.runtime.desktop import runner
        from branespace.app.runtime.desktop.files import json_bytes

        second, _ = self.add_consumer()
        other, _ = self.add_consumer("another-app", different_app=True)
        runner.record(self.paths, "stopped", attempts=[])
        runner.record(second, "needs_attention", attempts=[], reason="interrupted_start")
        with self.snapshot() as snapshot:
            snapshot.require_current()
            self.assertEqual(
                {consumer.paths.home for consumer in snapshot.consumers},
                {self.paths.home, second.home},
            )
            self.assertNotIn(other.home, {consumer.paths.home for consumer in snapshot.consumers})
            self.assertEqual(len(snapshot.sha256), 64)
            for consumer in snapshot.consumers:
                raw = json_bytes(consumer.evidence())
                self.assertNotIn(str(consumer.paths.home).encode(), raw)
                self.assertNotIn(b"ProgramArguments", raw)
        with self.assertRaisesRegex(DesktopServiceError, "registration_inventory_unavailable"):
            snapshot.require_current()

    def test_inventory_excludes_new_publication_removal_and_reregistration(self):
        from branespace.app.runtime.desktop import application, management
        from branespace.app.runtime.desktop.files import read_bytes

        before = (read_bytes(self.paths.selection), read_bytes(_startup_file(self.paths)))
        with (
            self.snapshot(),
            patch.object(management, "select", return_value=self.selection),
            patch.object(management, "_stop") as stop,
            patch.object(management, "_start") as start,
        ):
            calls = (
                lambda: management.install(self.paths, self.selection.spec),
                lambda: management.remove(self.paths),
                lambda: application.app_update_review_spec(
                    self.paths, self.selection.spec, expected_update="a" * 64
                ),
            )
            for call in calls:
                with (
                    self.subTest(call=call),
                    self.assertRaisesRegex(DesktopServiceError, "service_busy"),
                ):
                    call()
            start.assert_not_called()
            stop.assert_not_called()
        self.assertEqual(
            (read_bytes(self.paths.selection), read_bytes(_startup_file(self.paths))), before
        )

    def test_out_of_band_selection_or_definition_drift_invalidates_snapshot(self):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes

        with self.snapshot() as snapshot:
            changed = replace(
                self.selection,
                spec=replace(
                    self.selection.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64
                ),
            )
            write_bytes(self.paths.selection, json_bytes(changed.payload()), replace=True)
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot.require_current()
            write_bytes(self.paths.selection, json_bytes(self.selection.payload()), replace=True)
            path = _startup_file(self.paths)
            path.write_bytes(path.read_bytes() + b"changed")
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot.require_current()

    def test_orphan_definition_and_missing_definition_are_not_silently_ignored(self):
        contents = self.paths.selection.read_bytes()
        self.paths.selection.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("orphan startup entry was ignored")
        self.paths.selection.write_bytes(contents)
        self.paths.selection.chmod(0o600)
        _startup_file(self.paths).unlink()
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("missing startup entry was accepted")

    def test_retargeted_home_identity_invalidates_private_selection(self):
        old = load_installed_runtime_metadata(self.paths.home)
        replace_installed_runtime_metadata(
            self.paths.home,
            expected=old,
            replacement=replace(old, installation_id=str(uuid4())),
        )
        with self.assertRaisesRegex(DesktopServiceError, "installation_changed"), self.snapshot():
            self.fail("changed instance identity was accepted")

    def test_busy_instance_operator_releases_the_registration_gate(self):
        from branespace.app.runtime.desktop.files import locked, registration_locked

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
        from concurrent.futures import ThreadPoolExecutor

        with self.snapshot() as snapshot, ThreadPoolExecutor(max_workers=1) as executor:
            self.assertIsInstance(
                executor.submit(snapshot.require_current).exception(timeout=1), DesktopServiceError
            )

    def test_forked_process_cannot_reuse_inventory_custody(self):
        with self.snapshot() as snapshot:
            child = os.fork()
            if child == 0:
                try:
                    snapshot.require_current()
                except DesktopServiceError:
                    os._exit(0)
                os._exit(1)
            _, result = os.waitpid(child, 0)
            self.assertEqual(os.waitstatus_to_exitcode(result), 0)
            snapshot.require_current()

    def test_symlink_reference_cannot_hide_a_consumer(self):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.app.runtime.desktop.selection import parse

        alias = self.application.with_name("Alias.app")
        alias.symlink_to(self.application, target_is_directory=True)
        raw = json_bytes(self.selection.payload()).replace(
            str(self.application).encode(), str(alias).encode()
        )
        selected = parse(json.loads(raw))
        write_bytes(self.paths.selection, raw, replace=True)
        write_bytes(
            _startup_file(self.paths), _startup_definition(self.paths, selected), replace=True
        )
        with self.snapshot() as snapshot:
            self.assertEqual(len(snapshot.consumers), 1)
            self.assertEqual(snapshot.consumers[0].selection, selected)

    def test_symlinked_registration_directory_is_refused(self):
        previous = self.paths.directory.with_name(self.paths.directory.name + "-retained")
        self.paths.directory.rename(previous)
        self.paths.directory.symlink_to(previous, target_is_directory=True)
        with self.assertRaises(DesktopServiceError), self.snapshot():
            self.fail("indirect registration directory was admitted")

    def test_new_saved_consumer_invalidates_snapshot_even_when_added_out_of_band(self):
        with self.snapshot() as snapshot:
            self.add_consumer()
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot.require_current()

    def test_privileged_package_hook_cannot_inspect_private_selections(self):
        from branespace.app.runtime.custody import registrations

        with (
            patch.object(registrations.os, "getuid", return_value=0),
            patch.object(registrations, "read_json") as read,
        ):
            with (
                self.assertRaisesRegex(DesktopServiceError, "registration_inventory_unavailable"),
                self.snapshot(),
            ):
                self.fail("privileged private inspection was admitted")
            read.assert_not_called()

    def test_registration_gate_excludes_another_process_until_snapshot_closes(self):
        import subprocess
        import sys
        from pathlib import Path

        source = Path(__file__).resolve().parents[4]
        script = (
            "from pathlib import Path\n"
            "import sys\n"
            "from branespace.app.runtime.desktop.files import DesktopServiceError,registration_locked\n"
            "try:\n"
            " with registration_locked(Path(sys.argv[1])): pass\n"
            "except DesktopServiceError as error:\n"
            " print(str(error))\n"
            " raise SystemExit(17)\n"
        )

        def attempt():
            return subprocess.run(
                [sys.executable, "-B", "-c", script, str(self.paths.directory.parent)],
                cwd=source,
                env={"PYTHONPATH": str(source)},
                capture_output=True,
                timeout=5,
            )

        with self.snapshot() as snapshot:
            result = attempt()
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertEqual(result.stdout.strip(), b"service_busy")
            snapshot.require_current()
        result = attempt()
        self.assertEqual(result.returncode, 0, result.stderr)


class NormalUpdateRegistrationTests(unittest.TestCase):
    platform = "darwin"
    snapshot = RegisteredConsumerInventoryTests.snapshot
    add_consumer = RegisteredConsumerInventoryTests.add_consumer

    def setUp(self):
        RegisteredConsumerInventoryTests.setUp(self)
        self.binding = CoreStorageBinding(
            provider_id="storage.sqlite",
            profile="personal",
            contract_id="core.storage.v1",
            artifact_digest="a" * 64,
            destination="instance.sqlite3",
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
            initial_artifact_digest="a" * 64,
        )
        self.plan = self.plan_for(self.selection)
        self.verify = self.enterContext(
            patch.object(registration_update, "verify_web_shell_release")
        )
        self.capture = self.enterContext(
            patch.object(
                registration_update,
                "capture_settled_binding",
                return_value=self.plan.storage_after,
            )
        )
        self.select = self.enterContext(
            patch.object(
                registration_update,
                "selected_core_binding",
                return_value=self.plan.storage_after,
            )
        )

    def plan_for(self, selection):
        return registration_update.RegistrationUpdatePlan(
            str(uuid4()),
            selection,
            replace(
                selection,
                spec=replace(
                    selection.spec,
                    expected_compatibility_record_sha256="sha256:" + "b" * 64,
                ),
            ),
            self.binding,
            replace(self.binding, artifact_digest="b" * 64, selection_revision=2),
            False,
        )

    def publish(self, snapshot, custody, plan=None):
        return registration_update.publish_registration_update(
            snapshot, plan or self.plan, custody=custody
        )

    def journal(self):
        return read_json(self.paths.directory / "registration-update.json")

    def test_repair_reconstructs_original_inventory_without_writing_selection(self):
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            original = snapshot.sha256
            self.publish(snapshot, custody)
        with (
            self.snapshot() as snapshot,
            patch.object(registration_update, "write_bytes") as journal_write,
            patch.object(registrations, "write_bytes") as selection_write,
        ):
            self.assertNotEqual(snapshot.sha256, original)
            registration_update.reconcile_registration_origin(
                snapshot, (self.plan,), expected_sha256=original
            )
            self.assertEqual(snapshot.sha256, original)
            self.assertEqual(snapshot.consumers[0].selection, self.plan.before)
            snapshot.require_current()
            journal_write.assert_not_called()
            selection_write.assert_not_called()

    def test_repair_cannot_invent_a_missing_or_different_private_journal(self):
        from branespace.app.runtime.desktop.files import json_bytes

        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            original = snapshot.sha256
            self.publish(snapshot, custody)
        path, journal = self.paths.directory / "registration-update.json", self.journal()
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

    def test_completed_update_is_not_replayed_and_next_exact_update_gets_a_new_hold(self):
        from branespace.app.runtime.desktop.files import json_bytes

        path = self.paths.directory / "registration-update.json"
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.publish(snapshot, custody)
            completed = {**self.journal(), "phase": "completed"}
            write_bytes(path, json_bytes(completed), replace=True)
            self.assertFalse(registration_update.registration_update_pending(self.paths))
            with self.assertRaisesRegex(DesktopServiceError, "update_registration_changed"):
                self.publish(snapshot, custody)
            self.assertEqual(self.journal(), completed)
        next_plan = replace(
            self.plan,
            update_id=str(uuid4()),
            before=self.plan.after,
            after=replace(
                self.plan.after,
                spec=replace(
                    self.plan.after.spec, expected_compatibility_record_sha256="sha256:" + "c" * 64
                ),
            ),
            storage_before=self.plan.storage_after,
        )
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.assertEqual(self.publish(snapshot, custody, next_plan), "selected")
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertEqual(self.journal()["update_id"], next_plan.update_id)

    def test_selection_publication_preserves_identity_state_and_startup_definition(self):
        from branespace.app.runtime.desktop import runner

        runner.record(self.paths, "needs_attention", attempts=[1, 2], reason="backup_failed")
        original = (
            _startup_file(self.paths).read_bytes(),
            self.paths.state.read_bytes(),
            load_installed_runtime_metadata(self.paths.home),
        )
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            digest = snapshot.sha256
            self.assertEqual(self.publish(snapshot, custody), "selected")
            snapshot.require_current()
            self.assertEqual(snapshot.sha256, digest)
            self.assertEqual(snapshot.consumers[0].selection, self.plan.before)
            self.assertEqual(load(self.paths), self.plan.after)
            with (
                patch.object(registration_update, "write_bytes") as write,
                patch.object(registrations, "write_bytes") as selection_write,
            ):
                self.assertEqual(self.publish(snapshot, custody), "selected")
                write.assert_not_called()
                selection_write.assert_not_called()
        self.assertEqual(
            original,
            (
                _startup_file(self.paths).read_bytes(),
                self.paths.state.read_bytes(),
                load_installed_runtime_metadata(self.paths.home),
            ),
        )
        self.assertTrue(registration_update.registration_update_pending(self.paths))
        self.assertFalse(self.journal()["was_running"])
        raw = json.dumps(self.journal())
        self.assertNotIn(str(self.paths.home), raw)
        self.assertNotIn(self.binding.destination, raw)
        self.assertEqual(
            (self.paths.directory / "registration-update.json").stat().st_mode & 0o777, 0o600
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

    def test_same_storage_revision_is_allowed_for_a_shell_only_update(self):
        plan = replace(self.plan, storage_before=self.plan.storage_after)
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.assertEqual(self.publish(snapshot, custody, plan), "selected")

    def test_candidate_worker_can_run_outside_the_registered_interpreter_path(self):
        with self.assertRaisesRegex(DesktopServiceError, "interpreter_changed"):
            self.plan.after.require_runtime()
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.assertEqual(self.publish(snapshot, custody), "selected")
        self.assertEqual(
            self.verify.call_args.kwargs["expected_compatibility_record_sha256"],
            self.plan.after.spec.expected_compatibility_record_sha256,
        )
        self.assertEqual(
            self.verify.call_args.kwargs["core_wheel_path"], self.plan.after.spec.core_wheel_path
        )

    def test_same_release_reinstall_retains_selection_but_requires_its_new_update_hold(self):
        self.plan = replace(
            self.plan, after=self.plan.before, storage_after=self.plan.storage_before
        )
        self.capture.return_value = self.plan.storage_before
        self.select.return_value = self.plan.storage_before
        original = self.paths.selection.read_bytes()
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            with patch.object(registrations, "write_bytes") as write_selection:
                self.assertEqual(self.publish(snapshot, custody), "selected")
                write_selection.assert_not_called()
            self.assertTrue(registration_update.registration_update_pending(self.paths))
            self.assertEqual(self.journal()["update_id"], self.plan.update_id)
            self.assertEqual(self.journal()["before_sha256"], self.journal()["after_sha256"])
            self.assertEqual(self.paths.selection.read_bytes(), original)

    def test_registration_cannot_change_home_paths_pairing_or_database(self):
        changes = (
            {"after": replace(self.plan.after, installation_id=str(uuid4()))},
            {"after": replace(self.plan.after, interpreter=self.paths.home / "python")},
            {
                "after": replace(
                    self.plan.after, spec=replace(self.plan.after.spec, storage_setup=True)
                )
            },
            {
                "after": replace(
                    self.plan.after,
                    spec=replace(self.plan.after.spec, core_wheel_path=self.paths.home / "other"),
                )
            },
            {"storage_after": replace(self.plan.storage_after, destination="another.sqlite3")},
            {"storage_after": replace(self.plan.storage_after, history_id=str(uuid4()))},
            {"storage_after": replace(self.plan.storage_after, selection_revision=3)},
            {"was_running": 1},
            {"update_id": "not-an-update"},
        )
        for change in changes:
            with self.subTest(change=tuple(change)), self.assertRaises(DesktopServiceError):
                replace(self.plan, **change)
        self.assertFalse(registration_update.registration_update_pending(self.paths))

    def test_failed_release_or_selected_storage_validation_writes_nothing(self):
        from branespace.app.runtime.web_shell.release_custody import WebShellReleaseError

        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.verify.side_effect = WebShellReleaseError("candidate mismatch")
            with self.assertRaises(WebShellReleaseError):
                self.publish(snapshot, custody)
            self.verify.side_effect = None
            self.capture.return_value = self.binding
            with self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"):
                self.publish(snapshot, custody)
            self.capture.return_value = self.plan.storage_after
            self.select.return_value = self.binding
            with self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"):
                self.publish(snapshot, custody)
        self.assertFalse(registration_update.registration_update_pending(self.paths))
        self.assertEqual(load(self.paths), self.selection)

    def test_live_storage_and_registration_custody_are_required(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with self.snapshot() as snapshot:
            with personal_storage_maintenance(self.paths.home) as custody:
                pass
            with self.assertRaises(CoreStorageUnavailable):
                self.publish(snapshot, custody)
        with (
            personal_storage_maintenance(self.paths.home) as custody,
            self.assertRaises(DesktopServiceError),
        ):
            self.publish(snapshot, custody)
        self.verify.assert_not_called()
        self.assertFalse(registration_update.registration_update_pending(self.paths))

    def test_lost_selection_acknowledgement_reconciles_without_rewriting_selection(self):
        original = registrations.write_bytes

        def lost_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("selection fsync acknowledgement lost")

        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            with (
                patch.object(registrations, "write_bytes", side_effect=lost_ack),
                self.assertRaises(OSError),
            ):
                self.publish(snapshot, custody)
            self.assertEqual(self.journal()["phase"], "pending")
            self.assertEqual(load(self.paths), self.plan.after)
            snapshot.require_current()
        # Reconcile from a new coordinator lifetime with the same exact plan.
        with (
            self.snapshot() as snapshot,
            personal_storage_maintenance(self.paths.home) as custody,
            patch.object(registrations, "write_bytes") as write,
        ):
            self.assertEqual(self.publish(snapshot, custody), "selected")
            write.assert_not_called()

    def test_failure_before_selection_write_preserves_old_selection_and_pending_hold(self):
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            with (
                patch.object(registrations, "write_bytes", side_effect=OSError("write failed")),
                self.assertRaises(OSError),
            ):
                self.publish(snapshot, custody)
            self.assertEqual(self.journal()["phase"], "pending")
            self.assertEqual(load(self.paths), self.plan.before)
            snapshot.require_current()
            self.assertEqual(self.publish(snapshot, custody), "selected")

    def test_lost_selected_phase_acknowledgement_only_reads_back_exact_completion(self):
        original = registration_update.write_bytes

        def lost_ack(path, raw, **kwargs):
            original(path, raw, **kwargs)
            if json.loads(raw)["phase"] == "selected":
                raise OSError("phase publication acknowledgement lost")

        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            with (
                patch.object(registration_update, "write_bytes", side_effect=lost_ack),
                self.assertRaises(OSError),
            ):
                self.publish(snapshot, custody)
            with patch.object(registration_update, "write_bytes") as write:
                self.assertEqual(self.publish(snapshot, custody), "selected")
                write.assert_not_called()

    def test_known_publication_does_not_accept_unrelated_inventory_drift(self):
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.publish(snapshot, custody)
            self.add_consumer()
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                self.publish(snapshot, custody)

    def test_binding_drift_during_verification_is_rejected_before_registration_write(self):
        self.capture.side_effect = [self.plan.storage_after, self.binding]
        with (
            self.snapshot() as snapshot,
            personal_storage_maintenance(self.paths.home) as custody,
            self.assertRaisesRegex(DesktopServiceError, "storage_selection_changed"),
        ):
            self.publish(snapshot, custody)
        self.assertEqual(load(self.paths), self.plan.before)
        self.assertFalse(registration_update.registration_update_pending(self.paths))

    def test_changed_update_identity_cannot_reuse_or_replace_existing_journal(self):
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
            self.publish(snapshot, custody)
            contents = (self.paths.directory / "registration-update.json").read_bytes()
            for plan in (
                replace(self.plan, update_id=str(uuid4())),
                replace(self.plan, was_running=True),
            ):
                with self.assertRaisesRegex(DesktopServiceError, "update_registration_changed"):
                    self.publish(snapshot, custody, plan)
            self.assertEqual(
                (self.paths.directory / "registration-update.json").read_bytes(), contents
            )

    def test_ordinary_start_and_login_preserve_update_hold_and_existing_state(self):
        from branespace.app.runtime.desktop import management, runner

        runner.record(self.paths, "stopped", attempts=[1, 2])
        state = self.paths.state.read_bytes()
        with self.snapshot() as snapshot, personal_storage_maintenance(self.paths.home) as custody:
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
        from branespace.app.runtime.desktop import management, runner

        write_bytes(self.paths.directory / "registration-update.json", b'{"phase":"done"}')
        with patch.object(runner, "start_web_shell") as launch:
            self.assertEqual(runner.run(self.paths), 0)
            launch.assert_not_called()
        with self.assertRaisesRegex(DesktopServiceError, "invalid_update_registration"):
            management._start(self.paths, Mock())
        self.assertFalse(self.paths.state.exists())


class LinuxRegisteredConsumerInventoryTests(RegisteredConsumerInventoryTests):
    platform = "linux"

    def test_orphan_unit_cannot_hide_without_a_selection(self):
        orphan = self.paths.unit.with_name("ai.branespace.desktop." + "e" * 24 + ".service")
        write_bytes(orphan, b"[Service]\nExecStart=/bin/false\n")
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("orphan Linux startup entry was ignored")


class LinuxNormalUpdateRegistrationTests(NormalUpdateRegistrationTests):
    platform = "linux"
