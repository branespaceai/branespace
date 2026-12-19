import hashlib
import io
import json
import tarfile
import tempfile
import unittest
import zipfile
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.foundation.test_python_environment import (
    _demo_wheel_bytes,
    _locked_wheel,
    _record_bytes,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import locked_wheel_scripts
from tools.release_legal.licenses import declared_license, select_license
from tools.release_legal.model import ReleaseLegalError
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


class MacOSODBCPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.architecture = "arm64"
        self.library_architecture = None
        self.library_minimum = None
        self.enterContext(patch.object(macos_wheels.platform, "system", return_value="Darwin"))
        self.enterContext(
            patch.object(macos_wheels.platform, "machine", side_effect=lambda: self.architecture)
        )
        self.reviewed = {name: dict(record) for name, record in macos_wheels.PYODBC_INPUTS.items()}
        self.enterContext(patch.object(macos_wheels, "PYODBC_INPUTS", self.reviewed))
        self.source = self.root / "unixodbc.tar.gz"
        self.source.write_bytes(self.source_archive())
        self.enterContext(
            patch.object(macos_wheels, "UNIXODBC_SHA256", self.digest(self.source.read_bytes()))
        )

    @staticmethod
    def digest(contents):
        return hashlib.sha256(contents).hexdigest()

    @staticmethod
    def source_archive(extra=()):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for name in (
                "configure",
                "COPYING",
                "AUTHORS",
                "README",
                "libltdl/COPYING.LIB",
                "libltdl/README",
            ):
                contents = (name + " fixture\n").encode()
                item = tarfile.TarInfo("unixODBC-2.3.14/" + name)
                item.size = len(contents)
                item.mode = 0o755 if name == "configure" else 0o644
                archive.addfile(item, io.BytesIO(contents))
            for item, contents in extra:
                archive.addfile(item, io.BytesIO(contents))
        return output.getvalue()

    def wheel(self):
        info = "pyodbc-5.3.0.dist-info"
        native_tag = "macosx_11_0_arm64" if self.architecture == "arm64" else "macosx_10_15_x86_64"
        payloads = {
            "pyodbc.cpython-314-darwin.so": b"\xcf\xfa\xed\xfeoriginal",
            info + "/METADATA": (
                b"Metadata-Version: 2.4\nName: pyodbc\nVersion: 5.3.0\nLicense: MIT\n"
                b"License-File: LICENSE.txt\n\nFixture description.\n"
            ),
            info + "/WHEEL": (
                "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp314-cp314-" + native_tag + "\n"
            ).encode(),
            info + "/licenses/LICENSE.txt": b"MIT fixture\n",
        }
        record = info + "/RECORD"
        payloads[record] = _record_bytes(payloads, record_path=record)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, contents in sorted(payloads.items()):
                archive.writestr(name, contents)
        wheel = replace(
            _locked_wheel(
                "pyodbc",
                "5.3.0",
                output.getvalue(),
                source_url="https://example.invalid/upstream.whl",
            ),
            filename=self.reviewed[self.architecture]["filename"],
        )
        self.reviewed[self.architecture]["sha256"] = wheel.sha256
        return wheel

    def native(self, command, *, workspace, **kwargs):
        if command[0] == "/usr/bin/clang":
            return b"Apple clang fixture\n"
        if command[0] == "/usr/bin/xcrun":
            self.assertEqual(command[1:], ["--show-sdk-path"])
            return b"/SDKs/Default.sdk\n"
        if command[0] == "/usr/bin/plutil":
            self.assertEqual(command[-1], "/SDKs/Default.sdk/SDKSettings.plist")
            return b"27.0\n"
        if command[0].endswith("/configure"):
            self.assertFalse(Path(command[0]).is_absolute())
            self.assertIn("--with-included-ltdl", command)
            self.assertIn(
                "--sysconfdir=" + self.reviewed[self.architecture]["configuration"], command
            )
            self.assertTrue(any("-mmacosx-version-min=" in part for part in command))
            return b"configured\n"
        if command[0] == "/usr/bin/make":
            library = workspace / "DriverManager/.libs/libodbc.2.dylib"
            library.parent.mkdir(parents=True)
            library.write_bytes(b"\xcf\xfa\xed\xfebuilt")
            return b"compiled\n"
        if command[0] == "/usr/bin/lipo":
            return (self.library_architecture or self.architecture).encode()
        path = Path(command[-1])
        if command[0] == "/usr/bin/install_name_tool":
            path.write_bytes(path.read_bytes() + b"relocated")
        elif command[0] == "/usr/bin/codesign":
            path.write_bytes(path.read_bytes() + b"signed")
        elif "-L" in command:
            if path.suffix == ".so":
                load = (
                    "@loader_path/.dylibs/libodbc.2.dylib"
                    if b"relocated" in path.read_bytes()
                    else self.reviewed[self.architecture]["load"]
                )
                names = [load, "/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib"]
            else:
                names = ["@loader_path/libodbc.2.dylib", "/usr/lib/libSystem.B.dylib"]
            return (
                "image:\n" + "".join(f"\t{name} (compatibility version 1.0)\n" for name in names)
            ).encode()
        elif "-D" in command:
            return (
                b"image:\n@loader_path/libodbc.2.dylib\n"
                if path.suffix == ".dylib"
                else b"image:\n"
            )
        elif "-l" in command:
            minimum = self.library_minimum or self.reviewed[self.architecture]["minimum_macos"]
            return f"Load command 0\n cmd LC_BUILD_VERSION\n minos {minimum}\n".encode()
        return b""

    def test_source_and_native_wheel_authentication_precede_execution(self):
        wheel = self.wheel()
        for case in (
            "missing",
            "source-digest",
            "wheel-digest",
            "wrong-architecture",
            "unused-source",
        ):
            supplied = {"pyodbc": wheel}
            source = self.source
            if case == "missing":
                source = None
            elif case == "source-digest":
                source = self.root / "wrong.tar.gz"
                source.write_bytes(b"untrusted source")
            elif case == "wheel-digest":
                supplied["pyodbc"] = replace(wheel, contents=wheel.contents + b"changed")
            elif case == "wrong-architecture":
                self.architecture = "x86_64"
            else:
                supplied = {}
            with (
                self.subTest(case=case),
                patch.object(macos_wheels, "run_step") as run,
                self.assertRaises(ReleaseValidationError),
            ):
                macos_wheels.prepare_native_wheels(
                    supplied, workspace=self.root, unixodbc_source=source
                )
            run.assert_not_called()
            self.assertFalse((self.root / "native-wheels").exists())
            self.architecture = "arm64"

    def test_unsafe_source_members_are_rejected_without_extraction_or_execution(self):
        for case in ("escape", "symlink", "case-alias"):
            member = tarfile.TarInfo(
                "unixODBC-2.3.14/../../escape" if case == "escape" else "unixODBC-2.3.14/copying"
            )
            if case == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "/outside"
            contents = self.source_archive(((member, b""),))
            with self.subTest(case=case), self.assertRaises(ReleaseValidationError):
                macos_wheels._extract_odbc_source(contents, self.root / "extracted")
            self.assertFalse((self.root / "extracted").exists())

    def test_derivative_retains_exact_source_licenses_recipe_and_final_record_for_each_architecture(
        self,
    ):
        for architecture in ("arm64", "x86_64"):
            self.architecture = architecture
            wheel = self.wheel()
            workspace = self.root / architecture
            workspace.mkdir()
            with patch.object(macos_wheels, "run_step", side_effect=self.native):
                prepared, records = macos_wheels.prepare_native_wheels(
                    {"pyodbc": wheel}, workspace=workspace, unixodbc_source=self.source
                )
            derived = prepared["pyodbc"]
            self.assertIsNone(derived.source_url)
            self.assertNotEqual(derived.sha256, wheel.sha256)
            locked_wheel_scripts(derived)
            info = "pyodbc-5.3.0.dist-info"
            with zipfile.ZipFile(io.BytesIO(derived.contents)) as archive:
                self.assertEqual(
                    archive.read(info + "/native/unixODBC-2.3.14.tar.gz"), self.source.read_bytes()
                )
                metadata = BytesParser(policy=policy.compat32).parsebytes(
                    archive.read(info + "/METADATA")
                )
                self.assertEqual(
                    declared_license(metadata), "MIT AND LGPL-2.1-or-later AND GPL-2.0-or-later"
                )
                with self.assertRaisesRegex(ReleaseLegalError, "mandatory GPL-family"):
                    select_license(declared_license(metadata))
                self.assertIn("vendor/unixodbc/COPYING", metadata.get_all("License-File"))
                self.assertEqual(
                    archive.read(info + "/licenses/vendor/unixodbc/COPYING"), b"COPYING fixture\n"
                )
                recipe = json.loads(archive.read(info + "/native/unixodbc-build.json"))
                self.assertEqual(recipe["source"]["sha256"], self.digest(self.source.read_bytes()))
                self.assertEqual(recipe["architecture"], architecture)
                self.assertIn(b"signed", archive.read(".dylibs/libodbc.2.dylib"))
            self.assertEqual(len(records["pyodbc"]["images"]), 2)
            self.assertEqual(records["pyodbc"]["bundled_unixodbc"]["architecture"], architecture)
            self.assertEqual(wheel.sha256, self.digest(wheel.contents))

    def test_wrong_compiled_target_never_publishes_a_derived_wheel(self):
        wheel = self.wheel()
        for case in ("architecture", "minimum"):
            self.library_architecture = "x86_64" if case == "architecture" else None
            self.library_minimum = "27.0" if case == "minimum" else None
            workspace = self.root / case
            workspace.mkdir()
            with (
                self.subTest(case=case),
                patch.object(macos_wheels, "run_step", side_effect=self.native),
                self.assertRaises(ReleaseValidationError),
            ):
                macos_wheels.prepare_native_wheels(
                    {"pyodbc": wheel}, workspace=workspace, unixodbc_source=self.source
                )
            self.assertEqual(list((workspace / "native-wheels").glob("*.whl")), [])

    def test_added_payloads_cannot_supply_an_unchecked_record_or_escape(self):
        wheel = _locked_wheel("demo", "1.0", _demo_wheel_bytes())
        for name in ("demo-1.0.dist-info/RECORD", "../outside"):
            with self.subTest(path=name), self.assertRaises(ReleaseValidationError):
                macos_wheels._repack(wheel, {name: b"untrusted"})
