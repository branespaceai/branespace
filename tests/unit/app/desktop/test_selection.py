import json
import os
import plistlib
import unittest
from dataclasses import replace
from unittest.mock import patch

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
