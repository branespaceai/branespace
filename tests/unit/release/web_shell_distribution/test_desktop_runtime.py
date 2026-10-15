import contextlib
import hashlib
import io
import json
import os
import platform
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution import desktop_runtime, macos_python
from tools.web_shell.native import commands


class DesktopRuntimePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runtime = self.root / "runtime"

    def test_cli_reports_missing_native_source_before_preparation(self):
        arguments = [
            "desktop_runtime",
            "--python-installer",
            "python.pkg",
            "--wheelhouse",
            "wheels",
            "--dependency-lock",
            "lock.toml",
            "--output",
            "output",
            "--plugin-source",
            "source",
            "a" * 40,
            "plugins",
        ]
        error = io.StringIO()
        with (
            patch.object(sys, "argv", arguments),
            patch.object(desktop_runtime, "prepare_runtime") as prepare,
            contextlib.redirect_stderr(error),
            self.assertRaises(SystemExit) as raised,
        ):
            desktop_runtime.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--unixodbc-source", error.getvalue())
        prepare.assert_not_called()

    def test_signing_requires_unambiguous_public_identity_references(self):
        for identity, team in (
            ("-", "A1B2C3D4E5"),
            ("Developer ID", "A1B2C3D4E5"),
            ("A" * 40, "*"),
            (None, "A1B2C3D4E5"),
            ("A" * 40, None),
        ):
            with (
                self.subTest(identity=identity, team=team),
                self.assertRaises(ReleaseValidationError),
            ):
                macos_python.DeveloperID(identity, team)

    def test_signing_checks_actual_identity_entitlements_hardening_and_timestamp(self):
        signing = macos_python.DeveloperID("A" * 40, "A1B2C3D4E5")
        path = self.root / "library.dylib"
        path.write_bytes(b"inert native fixture")

        def native(command, **kwargs):
            self.assertTrue(kwargs["user_keychain"])
            self.assertNotIn("--deep", command)
            if "--sign" in command:
                self.assertEqual(command[command.index("--sign") + 1], signing.certificate_sha1)
                self.assertIn("--timestamp", command)
                self.assertEqual(command[command.index("--options") + 1], "runtime")
                self.assertEqual(
                    plistlib.loads(Path(command[command.index("--entitlements") + 1]).read_bytes()),
                    {},
                )
            if "--verify" in command:
                self.assertTrue(
                    command[command.index("-R") + 1].startswith("=anchor apple generic")
                )
                self.assertIn(signing.team_id, command[command.index("-R") + 1])
                self.assertIn("--all-architectures", command)
            if "--display" in command and "--entitlements" in command:
                return plistlib.dumps(actual_entitlements)
            if "--verbose=4" in command:
                (self.root / (kwargs["label"] + ".log")).write_text(details)
            return b""

        actual_entitlements = {}
        details = "CodeDirectory v=20500 size=1 flags=0x10000(runtime)\nTimestamp=fixture\n"
        with patch.object(macos_python, "run_step", side_effect=native):
            signing.sign(path, workspace=self.root, label="valid")
            actual_entitlements = {"com.apple.security.get-task-allow": True}
            with self.assertRaisesRegex(ReleaseValidationError, "entitlements"):
                signing.sign(path, workspace=self.root, label="unexpected-entitlements")
            actual_entitlements = {}
            for details in (
                "CodeDirectory v=20500 size=1 flags=0x0(none)\nTimestamp=fixture\n",
                "CodeDirectory v=20500 size=1 flags=0x10000(runtime)\n",
            ):
                with (
                    self.subTest(details=details),
                    self.assertRaisesRegex(
                        ReleaseValidationError, "hardened runtime or secure timestamp"
                    ),
                ):
                    signing.sign(path, workspace=self.root, label="missing-hardening")
        with (
            patch.object(macos_python, "run_step") as run,
            self.assertRaises(ReleaseValidationError),
        ):
            signing.sign(path, workspace=self.root, label="bad-profile", python_interpreter=True)
        run.assert_not_called()

    def test_keychain_home_is_available_only_to_codesign(self):
        result = SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")
        with patch.object(commands, "run_captured_process_result", return_value=result) as run:
            macos_python.run_step([sys.executable, "-V"], workspace=self.root, label="isolated")
            self.assertEqual(run.call_args.kwargs["environment"]["HOME"], str(self.root))
            macos_python.run_step(
                ["/usr/bin/codesign", "--verify", "fixture"],
                workspace=self.root,
                label="keychain",
                user_keychain=True,
            )
            self.assertEqual(
                run.call_args.kwargs["environment"],
                {
                    "HOME": str(Path.home()),
                    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                    "LANG": "C",
                },
            )
            with self.assertRaisesRegex(ReleaseValidationError, "only native signing"):
                macos_python.run_step(
                    [sys.executable, "-V"],
                    workspace=self.root,
                    label="rejected",
                    user_keychain=True,
                )
        self.assertEqual(run.call_count, 2)

    def test_python_signing_captures_final_bytes_and_limits_interpreter_exception(self):
        relatives = (
            "Python",
            "bin/python3.14",
            "Resources/Python.app/Contents/MacOS/Python",
            "Frameworks/Tcl.framework/Tcl",
            "Frameworks/Tk.framework/Tk",
        )
        for relative in relatives:
            path = self.runtime / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\xcf\xfa\xed\xfeoriginal")
        before = hashlib.sha256(b"\xcf\xfa\xed\xfeoriginal").hexdigest()

        def sign(_identity, path, **kwargs):
            target = path
            if path.name == "Python.app":
                target = path / "Contents/MacOS/Python"
            elif path.suffix == ".framework":
                target = path / path.stem
            target.write_bytes(target.read_bytes() + b"signed")

        signing = macos_python.DeveloperID("A" * 40, "A1B2C3D4E5")
        with patch.object(
            macos_python.DeveloperID, "sign", autospec=True, side_effect=sign
        ) as signer:
            report = macos_python.sign_python_runtime(
                self.runtime, signing=signing, workspace=self.root
            )
        self.assertEqual(set(report["images"]), set(relatives))
        for relative, image in report["images"].items():
            self.assertEqual(image["relocated_sha256"], before)
            self.assertEqual(
                image["signed_sha256"],
                hashlib.sha256((self.runtime / relative).read_bytes()).hexdigest(),
            )
        exceptions = [
            call.args[1] for call in signer.call_args_list if call.kwargs.get("python_interpreter")
        ]
        self.assertEqual(exceptions, [self.runtime / "Resources/Python.app"])
        (self.runtime / "lib/python3.14/site-packages").mkdir(parents=True)
        with (
            patch.object(macos_python.DeveloperID, "sign") as signer,
            self.assertRaisesRegex(ReleaseValidationError, "before installing"),
        ):
            macos_python.sign_python_runtime(self.runtime, signing=signing, workspace=self.root)
        signer.assert_not_called()

    def test_wrong_installer_hash_is_rejected_before_executing_anything(self):
        package = self.root / "python.pkg"
        package.write_bytes(b"wrong archive")
        with (
            patch.object(macos_python, "run_step") as run,
            self.assertRaisesRegex(ReleaseValidationError, "pinned PSF archive"),
        ):
            macos_python.extract_python(package, workspace=self.root, runtime=self.runtime)
        run.assert_not_called()
        self.assertFalse(self.runtime.exists())

    def test_wrong_signer_is_rejected_before_extracting_installer(self):
        package = self.root / "input.pkg"
        package.write_bytes(b"fixture archive")
        with (
            patch.object(
                macos_python, "PYTHON_SHA256", hashlib.sha256(package.read_bytes()).hexdigest()
            ),
            patch.object(macos_python, "run_step", return_value=b"Another developer") as run,
            self.assertRaisesRegex(ReleaseValidationError, "signer"),
        ):
            macos_python.extract_python(package, workspace=self.root, runtime=self.runtime)
        self.assertEqual(run.call_count, 1)
        self.assertIn("--check-signature", run.call_args.args[0])
        self.assertFalse(self.runtime.exists())

    def test_extraction_omits_build_objects_but_preserves_runtime_and_configuration(self):
        package = self.root / "input.pkg"
        package.write_bytes(b"fixture archive")
        expanded = self.root / "expanded"
        source = expanded / "Python_Framework.pkg/Payload/Versions/3.14"
        config = "lib/python3.14/config-3.14-darwin"
        retained = (
            "Python",
            "bin/python3.14",
            "Resources/Python.app/Contents/MacOS/Python",
            "lib/python3.14/encodings/__init__.py",
            f"{config}/Makefile",
        )
        for relative in (*retained, f"{config}/python.o", f"{config}/libpython.a"):
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
        for framework in ("Tcl", "Tk"):
            directory = source / "Frameworks" / f"{framework}.framework"
            (directory / "Versions/A").mkdir(parents=True)
            (directory / "Versions/Current").symlink_to("A")
            (directory / "PrivateHeaders").symlink_to("Versions/Current/PrivateHeaders")
        license_path = expanded / "Resources/License.rtf"
        license_path.parent.mkdir()
        license_path.write_bytes(b"complete license fixture")
        with (
            patch.object(
                macos_python, "PYTHON_SHA256", hashlib.sha256(package.read_bytes()).hexdigest()
            ),
            patch.object(
                macos_python,
                "run_step",
                side_effect=[
                    b"Developer ID Installer: Python Software Foundation (BMM5U3QVKW)",
                    b"",
                ],
            ),
        ):
            macos_python.extract_python(package, workspace=self.root, runtime=self.runtime)
        for relative in retained:
            self.assertEqual((self.runtime / relative).read_bytes(), relative.encode())
        self.assertFalse((self.runtime / config / "python.o").exists())
        self.assertFalse((self.runtime / config / "libpython.a").exists())
        self.assertEqual(
            (self.runtime / "PYTHON-INSTALLER-LICENSE.rtf").read_bytes(),
            license_path.read_bytes(),
        )

    def test_native_references_are_contained_and_framework_paths_are_relative(self):
        binary = self.runtime / "lib/extension.so"
        binary.parent.mkdir(parents=True)
        library = self.runtime / "Python"
        library.write_bytes(b"native fixture")
        reference = macos_python.relocated_reference(
            macos_python.FRAMEWORK_PREFIX + "/Python", binary=binary, runtime=self.runtime
        )
        self.assertEqual(reference, "@loader_path/../Python")
        macos_python.validate_native_reference(reference, binary=binary, runtime=self.runtime)
        for invalid in ("/opt/homebrew/lib/python.dylib", "@rpath/library", "/usr/lib/../../tmp/x"):
            with self.subTest(reference=invalid), self.assertRaises(ReleaseValidationError):
                macos_python.validate_native_reference(invalid, binary=binary, runtime=self.runtime)
        external = self.root / "external"
        external.write_bytes(b"external")
        (binary.parent / "alias").symlink_to(external)
        with self.assertRaises(ReleaseValidationError):
            macos_python.validate_native_reference(
                "@loader_path/alias", binary=binary, runtime=self.runtime
            )

    def test_installer_native_search_paths_are_not_silently_admitted(self):
        with self.assertRaisesRegex(ReleaseValidationError, "search path"):
            macos_python.require_closed_search_paths(
                b"Load command 1\n cmd LC_RPATH\n path /tmp (offset 12)\n"
            )

    def test_probe_rejects_host_import_path_or_wrong_native_build(self):
        valid = {
            "version": [3, 14, 5, "final", 0],
            "build": macos_python.PYTHON_BUILD,
            "machine": platform.machine(),
            "soabi": "cpython-314-darwin",
            "debug": 0,
            "prefix": str(self.runtime),
            "base_prefix": str(self.runtime),
            "executable": str(self.runtime / "bin/python3.14"),
            "search_path": [str(self.runtime / "lib/python3.14")],
            "tcl_library": str(self.runtime / "Frameworks/Tcl.framework/Scripts"),
        }
        for changes in (
            {"build": ["different", "build"]},
            {"search_path": ["/usr/local/lib/python3.14"]},
        ):
            with (
                self.subTest(changes=changes),
                patch.object(
                    macos_python, "run_step", return_value=json.dumps({**valid, **changes}).encode()
                ),
                self.assertRaisesRegex(ReleaseValidationError, "runtime identity"),
            ):
                macos_python.probe_python(self.runtime, workspace=self.root, label="probe")

    def test_inventory_is_location_independent_but_tracks_changes_and_rejects_links(self):
        self.runtime.mkdir()
        (self.runtime / "Python").write_bytes(b"native fixture")
        original = desktop_runtime.runtime_inventory(self.runtime)
        moved = self.root / "relocated"
        self.runtime.rename(moved)
        self.assertEqual(original, desktop_runtime.runtime_inventory(moved))
        (moved / "Python").write_bytes(b"changed")
        self.assertNotEqual(original, desktop_runtime.runtime_inventory(moved))
        os.link(moved / "Python", moved / "hardlink")
        with self.assertRaisesRegex(ReleaseValidationError, "unsupported filesystem"):
            desktop_runtime.runtime_inventory(moved)

    def test_failed_preparation_retains_diagnostics_and_never_publishes_output(self):
        lock = self.root / "lock.toml"
        lock.write_bytes(b"lock fixture")
        with (
            patch.object(desktop_runtime.sys, "platform", "darwin"),
            patch.object(desktop_runtime.platform, "machine", return_value="arm64"),
            patch.object(desktop_runtime, "inspect_locked_wheelhouse", return_value={}),
            patch.object(
                desktop_runtime,
                "capture_starter_plugins",
                side_effect=RuntimeError("fixture failure"),
            ),
            self.assertRaisesRegex(ReleaseValidationError, "private diagnostics"),
        ):
            desktop_runtime.prepare_runtime(
                package=self.root / "python.pkg",
                wheelhouse=self.root / "wheels",
                dependency_lock=lock,
                plugin_sources=(),
                output=self.root / "output",
            )
        self.assertFalse((self.root / "output").exists())
        failures = list(self.root.glob(".runtime-preparation-*/failure.json"))
        self.assertEqual(len(failures), 1)
        self.assertEqual(json.loads(failures[0].read_text()), {"error_type": "RuntimeError"})
        self.assertEqual(failures[0].stat().st_mode & 0o777, 0o600)

    def test_existing_output_is_preserved_before_input_work(self):
        self.runtime.mkdir()
        sentinel = self.runtime / "keep"
        sentinel.write_bytes(b"user data")
        with self.assertRaises(ReleaseValidationError):
            desktop_runtime.prepare_runtime(
                package=self.root / "python.pkg",
                wheelhouse=self.root / "wheels",
                dependency_lock=self.root / "lock",
                plugin_sources=(),
                output=self.runtime,
            )
        self.assertEqual(sentinel.read_bytes(), b"user data")

    def test_bounded_failed_command_preserves_log_and_phase(self):
        with self.assertRaisesRegex(ReleaseValidationError, "failed"):
            macos_python.run_step(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "print('fixture diagnostic');raise SystemExit(7)",
                ],
                workspace=self.root,
                label="failed-step",
                timeout=5,
            )
        self.assertIn("fixture diagnostic", (self.root / "failed-step.log").read_text())
        self.assertEqual(
            json.loads((self.root / "progress.json").read_text()),
            {
                "phase": "failed-step",
                "state": "failed",
            },
        )

    def test_short_timeout_records_failure_and_does_not_report_success(self):
        with self.assertRaises(ReleaseValidationError):
            macos_python.run_step(
                [sys.executable, "-I", "-B", "-c", "import time;time.sleep(2)"],
                workspace=self.root,
                label="timeout-step",
                timeout=0.1,
            )
        self.assertEqual(json.loads((self.root / "progress.json").read_text())["state"], "failed")
