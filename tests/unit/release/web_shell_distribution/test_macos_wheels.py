import hashlib
import io
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.foundation.test_python_environment import _demo_wheel_bytes, _locked_wheel
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import locked_wheel_scripts
from tools.web_shell.distribution import macos_wheels
from tools.web_shell.distribution.macos_python import DeveloperID

NATIVE = "demo/library.dylib"
RPATH = b"Load command 1\n cmd LC_RPATH\n path /build/unused (offset 12)\n"


class MacOSWheelPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.wheel = _locked_wheel(
            "demo",
            "1.0",
            _demo_wheel_bytes(extra_payloads={NATIVE: b"\xcf\xfa\xed\xfenative"}),
            source_url="https://example.invalid/upstream.whl",
        )
        self.enterContext(
            patch.object(
                macos_wheels,
                "SEARCH_PATH_REMOVALS",
                {self.wheel.sha256: {NATIVE: ["/build/unused"]}},
            )
        )

    def test_unknown_native_artifact_is_not_silently_normalized(self):
        with (
            patch.object(macos_wheels, "SEARCH_PATH_REMOVALS", {}),
            patch.object(macos_wheels, "run_step", side_effect=self.run_native) as run,
            self.assertRaisesRegex(ReleaseValidationError, "reviewed transformation"),
        ):
            macos_wheels.prepare_native_wheels({"demo": self.wheel}, workspace=self.root)
        self.assertFalse(
            any(call.args[0][0].endswith("install_name_tool") for call in run.call_args_list)
        )

    def run_native(self, command, **kwargs):
        if "-L" in command:
            return b"image:\n\t/usr/lib/libSystem.B.dylib (compatibility version 1.0)\n"
        if "-D" in command:
            return b"image:\n/DLC/library.dylib\n"
        if command[0] == "/usr/bin/install_name_tool":
            self.assertEqual(command[1:3], ["-delete_rpath", "/build/unused"])
            Path(command[-1]).write_bytes(b"\xcf\xfa\xed\xfenormalized")
        if "-l" in command:
            return (
                b"Load command 0\n cmd LC_UUID\n" if kwargs["label"].endswith("-after") else RPATH
            )
        return b""

    def test_derived_wheel_is_deterministic_authenticated_and_does_not_impersonate_upstream(self):
        original = self.wheel.contents
        results = []
        for directory in ("first", "second"):
            work = self.root / directory
            work.mkdir()
            with patch.object(macos_wheels, "run_step", side_effect=self.run_native):
                wheels, records = macos_wheels.prepare_native_wheels(
                    {"demo": self.wheel}, workspace=work
                )
            derived = wheels["demo"]
            locked_wheel_scripts(derived)
            self.assertIsNone(derived.source_url)
            self.assertNotEqual(derived.sha256, self.wheel.sha256)
            self.assertEqual(records["demo"]["original_wheel_sha256"], self.wheel.sha256)
            self.assertEqual(records["demo"]["derived_wheel_sha256"], derived.sha256)
            self.assertEqual(records["demo"]["images"][NATIVE]["removed_rpaths"], ["/build/unused"])
            with zipfile.ZipFile(io.BytesIO(derived.contents)) as archive:
                self.assertEqual(archive.read(NATIVE), b"\xcf\xfa\xed\xfenormalized")
                self.assertEqual(archive.read("demo/__init__.py"), b"VALUE = 'locked'\n")
            results.append((derived.contents, records))
        self.assertEqual(results[0], results[1])
        self.assertEqual(original, self.wheel.contents)

    def test_used_rpath_is_refused_before_native_mutation(self):
        def used(command, **kwargs):
            if "-L" in command:
                return b"image:\n\t@rpath/live.dylib (compatibility version 1.0)\n"
            return self.run_native(command, **kwargs)

        with (
            patch.object(macos_wheels, "run_step", side_effect=used) as run,
            self.assertRaisesRegex(ReleaseValidationError, "used native"),
        ):
            macos_wheels.prepare_native_wheels({"demo": self.wheel}, workspace=self.root)
        self.assertFalse(
            any(call.args[0][0].endswith("install_name_tool") for call in run.call_args_list)
        )

    def test_remaining_rpath_is_rejected_after_transform(self):
        def retained(command, **kwargs):
            return RPATH if "-l" in command else self.run_native(command, **kwargs)

        with (
            patch.object(macos_wheels, "run_step", side_effect=retained),
            self.assertRaisesRegex(ReleaseValidationError, "search path"),
        ):
            macos_wheels.prepare_native_wheels({"demo": self.wheel}, workspace=self.root)

    def test_input_hash_failure_precedes_extraction_or_execution(self):
        wheel = replace(self.wheel, contents=self.wheel.contents + b"changed")
        with (
            patch.object(macos_wheels, "run_step") as run,
            self.assertRaises(ReleaseValidationError),
        ):
            macos_wheels.prepare_native_wheels({"demo": wheel}, workspace=self.root)
        run.assert_not_called()
        self.assertFalse((self.root / "native-wheels/demo").exists())

    def test_unmodified_wheel_preserves_original_archive_identity(self):
        with patch.object(macos_wheels, "run_step", return_value=b"Load command 0\n cmd LC_UUID\n"):
            wheels, records = macos_wheels.prepare_native_wheels(
                {"demo": self.wheel}, workspace=self.root
            )
        self.assertIs(wheels["demo"], self.wheel)
        self.assertEqual(records, {})

    def test_signed_wheel_binds_final_bytes_without_impersonating_upstream(self):
        signing = DeveloperID("A" * 40, "A1B2C3D4E5")

        def no_rpath(command, **kwargs):
            return (
                b"Load command 0\n cmd LC_UUID\n"
                if "-l" in command
                else self.run_native(command, **kwargs)
            )

        def sign(_identity, binary, **kwargs):
            binary.write_bytes(b"\xcf\xfa\xed\xfesigned fixture")

        original = self.wheel.contents
        with (
            patch.object(macos_wheels, "run_step", side_effect=no_rpath),
            patch.object(DeveloperID, "sign", autospec=True, side_effect=sign) as signer,
        ):
            wheels, records = macos_wheels.prepare_native_wheels(
                {"demo": self.wheel}, workspace=self.root, signing=signing
            )
        signer.assert_called_once()
        derived = wheels["demo"]
        locked_wheel_scripts(derived)
        self.assertIsNone(derived.source_url)
        self.assertNotEqual(derived.sha256, self.wheel.sha256)
        image = records["demo"]["images"][NATIVE]
        self.assertEqual(image["removed_rpaths"], [])
        with zipfile.ZipFile(io.BytesIO(derived.contents)) as archive:
            self.assertEqual(archive.read(NATIVE), b"\xcf\xfa\xed\xfesigned fixture")
            self.assertEqual(
                image["derived_sha256"], hashlib.sha256(archive.read(NATIVE)).hexdigest()
            )
            self.assertEqual(archive.read("demo/__init__.py"), b"VALUE = 'locked'\n")
        self.assertEqual(records["demo"]["signing"]["team_id"], signing.team_id)
        self.assertEqual(self.wheel.contents, original)

    def test_failed_signature_verification_never_publishes_a_derived_wheel(self):
        signing = DeveloperID("A" * 40, "A1B2C3D4E5")
        with (
            patch.object(macos_wheels, "run_step", side_effect=self.run_native),
            patch.object(DeveloperID, "sign", side_effect=ReleaseValidationError("wrong team")),
            self.assertRaisesRegex(ReleaseValidationError, "wrong team"),
        ):
            macos_wheels.prepare_native_wheels(
                {"demo": self.wheel}, workspace=self.root, signing=signing
            )
        self.assertEqual(list((self.root / "native-wheels").glob("*.whl")), [])
        locked_wheel_scripts(self.wheel)

    def test_pure_python_wheel_remains_byte_exact_in_signing_mode(self):
        wheel = _locked_wheel("demo", "1.0", _demo_wheel_bytes())
        with patch.object(DeveloperID, "sign") as signer:
            wheels, records = macos_wheels.prepare_native_wheels(
                {"demo": wheel}, workspace=self.root, signing=DeveloperID("A" * 40, "A1B2C3D4E5")
            )
        signer.assert_not_called()
        self.assertIs(wheels["demo"], wheel)
        self.assertEqual(records, {})
