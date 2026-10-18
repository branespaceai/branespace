import json
import os
import plistlib
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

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
from tests.unit.app.desktop.fixtures import prepared


class DesktopSelectionTests(unittest.TestCase):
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


@unittest.skipUnless(
    os.name == "posix" and os.getuid() != 0, "Personal native inventory requires an OS user"
)
class RegisteredConsumerInventoryTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.desktop import application
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.app.runtime.desktop.launchd import definition

        self.paths, old = prepared(self)
        self.application = self.paths.user_home / "Applications/Branespace.app"
        resources = self.application / "Contents/Resources"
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
        write_bytes(self.paths.plist, definition(self.paths, self.selection))

    def add_consumer(self, name="other", *, different_app=False):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.app.runtime.desktop.launchd import definition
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
        write_bytes(paths.plist, definition(paths, selected))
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

        before = (read_bytes(self.paths.selection), read_bytes(self.paths.plist))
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
        self.assertEqual((read_bytes(self.paths.selection), read_bytes(self.paths.plist)), before)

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
            self.paths.plist.write_bytes(self.paths.plist.read_bytes() + b"changed")
            with self.assertRaisesRegex(DesktopServiceError, "registration_changed"):
                snapshot.require_current()

    def test_orphan_definition_and_missing_definition_are_not_silently_ignored(self):
        contents = self.paths.selection.read_bytes()
        self.paths.selection.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "registration_changed"), self.snapshot():
            self.fail("orphan startup entry was ignored")
        self.paths.selection.write_bytes(contents)
        self.paths.selection.chmod(0o600)
        self.paths.plist.unlink()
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

    def test_symlink_reference_cannot_hide_a_consumer(self):
        from branespace.app.runtime.desktop.files import json_bytes, write_bytes
        from branespace.app.runtime.desktop.launchd import definition
        from branespace.app.runtime.desktop.selection import parse

        alias = self.application.with_name("Alias.app")
        alias.symlink_to(self.application, target_is_directory=True)
        raw = json_bytes(self.selection.payload()).replace(
            str(self.application).encode(), str(alias).encode()
        )
        selected = parse(json.loads(raw))
        write_bytes(self.paths.selection, raw, replace=True)
        write_bytes(self.paths.plist, definition(self.paths, selected), replace=True)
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
