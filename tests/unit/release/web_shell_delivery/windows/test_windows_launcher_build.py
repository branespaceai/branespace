"""Preparation failure boundaries and the fixed unsigned Windows image profile."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import launcher

IMPORTS = (
    b"DLL Name: KERNEL32.dll\nDLL Name: msvcrt.dll\nDLL Name: SHELL32.dll\nDLL Name: ADVAPI32.dll\n"
)
SOURCE = Path(launcher.__file__).parents[1] / "launchers"
MANIFEST = (SOURCE / "BranespaceService.manifest").read_bytes()


def fixture_image(manifest=MANIFEST):
    image = bytearray(1536)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x80)
    struct.pack_into("<4sHHIIIHH", image, 0x80, b"PE\0\0", 0x8664, 1, 0, 0, 0, 240, 0x22)
    optional = 0x98
    struct.pack_into("<H", image, optional, 0x20B)
    struct.pack_into("<HH", image, optional + 68, 2, 0x160)
    struct.pack_into("<I", image, optional + 108, 16)
    struct.pack_into("<II", image, optional + 128, 0x1000, 1024)
    struct.pack_into("<8sIIII", image, optional + 240, b".rsrc\0\0\0", 1024, 0x1000, 1024, 512)
    for offset, identifier, target in ((0, 24, 0x80000018), (24, 1, 0x80000030), (48, 1033, 72)):
        struct.pack_into("<HHII", image, 512 + offset + 12, 0, 1, identifier, target)
    struct.pack_into("<IIII", image, 512 + 72, 0x1058, len(manifest), 0, 0)
    image[600 : 600 + len(manifest)] = manifest
    return bytes(image)


def desktop_fixture(manifest, icon):
    """Create the three standard PE resources emitted by a Windows resource compiler."""
    count = struct.unpack_from("<H", icon, 4)[0]
    images, group = {}, bytearray(icon[:6])
    for index in range(count):
        entry = 6 + 16 * index
        size, start = struct.unpack_from("<II", icon, entry + 8)
        images[index + 1] = {1033: icon[start : start + size]}
        group.extend(icon[entry : entry + 12] + struct.pack("<H", index + 1))
    data = bytearray()

    def directory(entries):
        base = len(data)
        data.extend(bytes(16 + 8 * len(entries)))
        struct.pack_into("<H", data, base + 14, len(entries))
        for index, (key, value) in enumerate(entries.items()):
            if isinstance(value, dict):
                target = directory(value) | 0x80000000
            else:
                target = len(data)
                data.extend(struct.pack("<IIII", 0x1000 + target + 16, len(value), 0, 0))
                data.extend(value)
                data.extend(bytes(-len(data) % 4))
            struct.pack_into("<II", data, base + 16 + 8 * index, key, target)
        return base

    directory({3: images, 14: {1: {1033: bytes(group)}}, 24: {1: {1033: manifest}}})
    image = bytearray(fixture_image(manifest)[:512])
    struct.pack_into("<II", image, 0x98 + 128, 0x1000, len(data))
    struct.pack_into("<III", image, 0x98 + 240 + 8, len(data), 0x1000, len(data))
    return bytes(image + data)


class WindowsLauncherImageTests(unittest.TestCase):
    def inspect(self, image, manifest=MANIFEST, report=IMPORTS):
        return launcher.inspect_image(image, manifest=manifest, imports_report=report)

    def test_exact_gui_image_with_one_non_elevating_manifest(self):
        result = self.inspect(fixture_image())
        self.assertEqual(result["architecture"], "x86_64")
        self.assertEqual(result["subsystem"], "windows_gui")
        self.assertEqual(result["requested_execution_level"], "asInvoker")
        self.assertIs(result["ui_access"], False)
        self.assertEqual(result["manifest_sha256"], hashlib.sha256(MANIFEST).hexdigest())

    def test_desktop_image_requires_its_own_manifest_and_user32_dependency(self):
        manifest = (SOURCE / "Branespace.manifest").read_bytes()
        report = IMPORTS + b"DLL Name: USER32.dll\nDLL Name: BCRYPT.dll\n"
        result = launcher.inspect_image(
            fixture_image(manifest), manifest=manifest, imports_report=report, entrypoint="desktop"
        )
        self.assertEqual(result["subsystem"], "windows_gui")
        self.assertIn("USER32.dll", result["imports"])
        icon = (SOURCE / "Branespace.ico").read_bytes()
        branded = desktop_fixture(manifest, icon)
        launcher.inspect_image(
            branded, manifest=manifest, imports_report=report, entrypoint="desktop", icon=icon
        )
        with self.assertRaisesRegex(ReleaseValidationError, "icon"):
            launcher.inspect_image(
                branded,
                manifest=manifest,
                imports_report=report,
                entrypoint="desktop",
                icon=icon[:-1] + bytes([icon[-1] ^ 1]),
            )
        for entrypoint, candidate, dependencies in (
            ("desktop", MANIFEST, report),
            ("service", manifest, report),
            ("desktop", manifest, IMPORTS),
            ("desktop", manifest, report + b"DLL Name: unexpected.dll\n"),
            ("unknown", manifest, report),
        ):
            with self.subTest(entrypoint=entrypoint), self.assertRaises(ReleaseValidationError):
                launcher.inspect_image(
                    fixture_image(candidate),
                    manifest=candidate,
                    imports_report=dependencies,
                    entrypoint=entrypoint,
                )

    def test_rejects_wrong_headers_flags_and_extra_directories(self):
        cases = (
            (0x3C, "<I", 0xFFFFFFFF),
            (0x84, "<H", 0x14C),
            (0x86, "<H", 0),
            (0x86, "<H", 97),
            (0x88, "<I", 1234),
            (0x94, "<H", 224),
            (0x96, "<H", 0x2022),
            (0x98, "<H", 0x10B),
            (0x98 + 68, "<H", 3),
            (0x98 + 70, "<H", 0x140),
            (0x98 + 70, "<H", 0x60),
            (0x98 + 108, "<I", 2),
            (0x98 + 112 + 4 * 8, "<I", 1),
            (0x98 + 112 + 13 * 8, "<I", 1),
        )
        for offset, format, value in cases:
            with self.subTest(offset=offset, value=value):
                image = bytearray(fixture_image())
                struct.pack_into(format, image, offset, value)
                with self.assertRaises(ReleaseValidationError):
                    self.inspect(bytes(image))

    def test_rejects_truncated_or_ambiguous_manifest_resources(self):
        cases = (
            (0x98 + 128, 0xFFFFFFF0),
            (0x98 + 132, 65537),
            (0x98 + 240 + 20, 1535),
            (512 + 16, 23),
            (512 + 20, 0x8000FFFF),
            (512 + 40, 2),
            (512 + 68, 0x80000048),
            (512 + 72, 0xFFFFFFF0),
            (512 + 76, 16385),
            (512 + 84, 1),
        )
        for offset, value in cases:
            with self.subTest(offset=offset, value=value):
                image = bytearray(fixture_image())
                struct.pack_into("<I", image, offset, value)
                with self.assertRaises(ReleaseValidationError):
                    self.inspect(bytes(image))
        for truncated in (b"", b"MZ", fixture_image()[:512], fixture_image()[:800]):
            with self.assertRaises(ReleaseValidationError):
                self.inspect(truncated)

    def test_manifest_must_match_and_cannot_request_elevation_or_ui_access(self):
        with self.assertRaises(ReleaseValidationError):
            self.inspect(fixture_image(), manifest=MANIFEST + b"\n")
        for manifest in (
            MANIFEST.replace(b"asInvoker", b"requireAdministrator"),
            MANIFEST.replace(b'uiAccess="false"', b'uiAccess="true"'),
            MANIFEST.replace(b'processorArchitecture="amd64"', b'processorArchitecture="x86"'),
            b"<!DOCTYPE assembly>" + MANIFEST,
            MANIFEST.replace(b"<assembly ", b"<incorrect ").replace(
                b"</assembly>", b"</incorrect>"
            ),
            MANIFEST.replace(b'manifestVersion="1.0"', b'manifestVersion="2.0"'),
        ):
            with (
                self.subTest(manifest=hashlib.sha256(manifest).hexdigest()),
                self.assertRaises(ReleaseValidationError),
            ):
                self.inspect(fixture_image(manifest), manifest=manifest)

    def test_native_dependency_inventory_is_closed(self):
        for report in (
            b"",
            IMPORTS + b"DLL Name: unexpected.dll\n",
            IMPORTS.replace(b"msvcrt.dll", b"KERNEL32.dll"),
            IMPORTS + b"\xff",
        ):
            with self.assertRaises(ReleaseValidationError):
                self.inspect(fixture_image(), report=report)


@unittest.skipUnless(os.name == "posix", "Preparation requires the POSIX builder publication path")
class WindowsLauncherPreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / "workspace"
        self.output = self.root / "prepared"
        self.calls = []

    def run_step(self, command, *, workspace, label, timeout):
        self.calls.append((command, label, timeout))
        if label.endswith("-version"):
            return b"fixture compiler version\n"
        if label == "compile-launcher":
            (workspace / "BranespaceService.exe").write_bytes(fixture_image())
        return IMPORTS if label == "inspect-image" else b""

    def prepare(self):
        with (
            patch.object(launcher.platform, "system", return_value="Linux"),
            patch.object(launcher, "run_step", side_effect=self.run_step),
        ):
            return launcher.prepare_launcher(workspace=self.workspace, output=self.output)

    def test_publishes_exact_inputs_image_and_explicit_unqualified_record(self):
        record = self.prepare()
        self.assertIs(record["release_qualified"], False)
        self.assertIs(record["publication_eligible"], False)
        self.assertIs(record["signed"], False)
        self.assertEqual(json.loads((self.output / "preparation.json").read_bytes()), record)
        image = (self.output / "BranespaceService.exe").read_bytes()
        self.assertEqual(image, fixture_image())
        self.assertEqual(record["image"]["sha256"], hashlib.sha256(image).hexdigest())
        for name, facts in record["sources"].items():
            captured = (self.workspace / name).read_bytes()
            source = (
                SOURCE.parent
                / (
                    "preparation"
                    if name.endswith(".py")
                    else "custody"
                    if name.startswith(("application_", "consumer_"))
                    else "launchers"
                )
                / name
            )
            self.assertEqual(captured, source.read_bytes())
            self.assertEqual(
                facts, {"sha256": hashlib.sha256(captured).hexdigest(), "bytes": len(captured)}
            )
        self.assertEqual(
            json.loads((self.workspace / "progress.json").read_text()),
            {"phase": "complete", "state": "passed"},
        )
        self.assertTrue(all(Path(c[0][0]).is_absolute() and c[2] <= 120 for c in self.calls))

    def test_desktop_build_captures_its_exact_entry_and_keeps_service_separate(self):
        manifest = (SOURCE / "Branespace.manifest").read_bytes()
        commands = []

        def run(command, **options):
            commands.append(command)
            if options["label"].endswith("-version"):
                return b"fixture compiler version\n"
            if options["label"] == "compile-launcher":
                icon = (self.workspace / "Branespace.ico").read_bytes()
                (self.workspace / "Branespace.exe").write_bytes(desktop_fixture(manifest, icon))
            return (
                IMPORTS + b"DLL Name: USER32.dll\nDLL Name: BCRYPT.dll\n"
                if options["label"] == "inspect-image"
                else b""
            )

        with (
            patch.object(launcher.platform, "system", return_value="Linux"),
            patch.object(launcher, "run_step", side_effect=run),
        ):
            record = launcher.prepare_launcher(
                workspace=self.workspace, output=self.output, entrypoint="desktop"
            )
        self.assertEqual(record["entrypoint"], "desktop")
        self.assertEqual(record["schema"], "branespace.windows_desktop_launcher_preparation.v1")
        self.assertEqual(record["image"]["name"], "Branespace.exe")
        self.assertIn("desktop_arguments.h", record["sources"])
        self.assertNotIn("BranespaceService.c", record["sources"])
        icon = (SOURCE / "Branespace.ico").read_bytes()
        self.assertEqual(
            (self.output / "Branespace.exe").read_bytes(), desktop_fixture(manifest, icon)
        )
        compiler = next(command for command in commands if "Branespace.c" in command)
        self.assertIn("-luser32", compiler)

    def test_existing_result_is_never_overwritten(self):
        self.output.mkdir()
        (self.output / "keep").write_text("retained")
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.assertEqual((self.output / "keep").read_text(), "retained")
        self.assertFalse(self.workspace.exists())
        self.assertEqual(self.calls, [])

    def test_compiler_failure_preserves_captured_inputs_and_never_publishes(self):
        with (
            patch.object(launcher.platform, "system", return_value="Linux"),
            patch.object(
                launcher, "run_step", side_effect=ReleaseValidationError("fixture failure")
            ),
            self.assertRaises(ReleaseValidationError),
        ):
            launcher.prepare_launcher(workspace=self.workspace, output=self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual((self.workspace / "BranespaceService.manifest").read_bytes(), MANIFEST)
        self.assertEqual(
            json.loads((self.workspace / "failure.json").read_text()),
            {"error_type": "ReleaseValidationError"},
        )

    def test_failed_image_inspection_never_publishes(self):
        with (
            patch.object(
                launcher, "inspect_image", side_effect=ReleaseValidationError("invalid image")
            ),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertFalse(self.output.exists())
        self.assertTrue((self.workspace / "BranespaceService.exe").is_file())
        self.assertTrue((self.workspace / "failure.json").is_file())

    def test_target_appearing_at_publication_is_retained(self):
        original = launcher.publish_directory_no_replace

        def raced(stage, output):
            output.mkdir()
            (output / "keep").write_text("concurrent output")
            return original(stage, output)

        with (
            patch.object(launcher, "publish_directory_no_replace", side_effect=raced),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertEqual(list(self.output.iterdir()), [self.output / "keep"])
        self.assertEqual((self.output / "keep").read_text(), "concurrent output")
        self.assertTrue((self.workspace / "failure.json").is_file())


class WindowsDesktopArgumentsTests(unittest.TestCase):
    @unittest.skipUnless(
        os.name == "posix" and shutil.which("cc"), "A local C compiler is required"
    )
    def test_actual_desktop_command_has_fixed_layout_and_bounded_quoted_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "desktop-arguments"
            command = [
                shutil.which("cc"),
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Wconversion",
                "-I",
                str(SOURCE),
                str(Path(__file__).with_name("desktop_arguments.c")),
                "-o",
                str(binary),
            ]
            compiled = subprocess.run(command, capture_output=True, timeout=30)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            checked = subprocess.run([str(binary)], capture_output=True, timeout=5)
            self.assertEqual(checked.returncode, 0, checked.stderr)


if __name__ == "__main__":
    unittest.main()
