"""Offline ZIP admission with Windows path and native-image counterexamples."""

import hashlib
import io
import json
import stat
import struct
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import python_input as source


def image(machine=0x8664, magic=0x20B):
    raw = bytearray(154)
    raw[:2], raw[128:132] = b"MZ", b"PE\0\0"
    struct.pack_into("<I", raw, 60, 128)
    struct.pack_into("<H", raw, 132, machine)
    struct.pack_into("<H", raw, 150, 0x0002)
    struct.pack_into("<H", raw, 152, magic)
    return bytes(raw)


def archive_bytes(*, extra=(), replace=None, architecture="x86_64"):
    target = source.python_target(architecture)
    files = {
        name: image(target.machine)
        for name in (
            "python.exe",
            "pythonw.exe",
            "python314.dll",
            "python3.dll",
            "DLLs/_tkinter.pyd",
            "DLLs/tcl90.dll",
            "DLLs/tcl9tk90.dll",
            "DLLs/_sqlite3.pyd",
            "DLLs/sqlite3.dll",
            "DLLs/_ssl.pyd",
            "vcruntime140.dll",
            "vcruntime140_1.dll",
        )
    }
    files.update(
        {
            "LICENSE.txt": b"fixture license\n",
            "Lib/os.py": b"# fixture\n",
            "Lib/encodings/__init__.py": b"",
            "Lib/tkinter/__init__.py": b"# fixture\n",
            "__install__.json": json.dumps(
                {
                    "schema": 1,
                    "id": f"pythoncore-{target.tag}",
                    "company": "PythonCore",
                    "sort-version": "3.14.8",
                    "tag": target.tag,
                    "url": target.url,
                    "executable": ".\\python.exe",
                }
            ).encode(),
        }
    )
    files.update(replace or {})
    stream = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as zip:
        warnings.simplefilter("ignore", UserWarning)
        for name, raw in (*files.items(), *extra):
            zip.writestr(name, raw)
    return stream.getvalue()


class PythonInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "python.zip"

    def inspect(self, raw, *, architecture="x86_64"):
        self.path.write_bytes(raw)
        name = "ARM64_SOURCE_SHA256" if architecture == "arm64" else "SOURCE_SHA256"
        with patch.object(source, name, hashlib.sha256(raw).hexdigest()):
            return source.inspect_python_input(self.path, architecture=architecture)

    def test_complete_capture_keeps_empty_modules_licenses_and_directories(self):
        raw = archive_bytes(extra=(("empty/", b""),))
        captured = self.inspect(raw)
        self.assertEqual(captured.contents, raw)
        self.assertEqual(captured.files["Lib/encodings/__init__.py"]["bytes"], 0)
        self.assertEqual(
            captured.files["LICENSE.txt"]["sha256"],
            hashlib.sha256(b"fixture license\n").hexdigest(),
        )
        self.assertIn("empty", captured.directories)
        self.assertIn("Lib/encodings", captured.directories)
        self.assertIn("DLLs/_tkinter.pyd", captured.native_images)
        self.path.unlink()
        self.assertEqual(captured.contents, raw)

    def test_hash_refusal_precedes_archive_parsing(self):
        self.path.write_bytes(b"untrusted input")
        with (
            patch.object(zipfile, "ZipFile") as opened,
            self.assertRaisesRegex(ReleaseValidationError, "digest differs"),
        ):
            source.inspect_python_input(self.path)
        opened.assert_not_called()

    def test_windows_aliases_and_escapes_are_rejected(self):
        names = (
            "../escape.py",
            "/absolute.py",
            "C:/drive.py",
            "Lib\\escape.py",
            "Lib/./dot.py",
            "Lib//duplicate.py",
            "Lib/CON.txt",
            "Lib/LPT1",
            "Lib/stream:other",
            "Lib/trailing.",
            "Lib/trailing ",
            "Lib/tab\t.py",
            "Lib/null-byte\0.py",
            "lib/another.py",
            "Lib/OS.py",
            "python.exe/child",
        )
        for name in names:
            # ZipInfo normalizes backslashes on Windows and truncates NULs. Patch both
            # equal-length header names afterward so this is a malformed archive
            # on every host, not a test of the writer's normalization.
            stored = name.replace("\\", "/").replace("\0", "X")
            raw = archive_bytes(extra=((stored, b"fixture"),))
            if stored != name:
                self.assertEqual(raw.count(stored.encode()), 2)
                raw = raw.replace(stored.encode(), name.encode())
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                self.inspect(raw)

    def test_duplicates_file_directory_collision_and_special_entries_are_rejected(self):
        link = zipfile.ZipInfo("Lib/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for extra in (
            (("python.exe", image()),),
            (("python.exe/", b""),),
            ((link, b"os.py"),),
        ):
            with self.subTest(extra=extra), self.assertRaises(ReleaseValidationError):
                self.inspect(archive_bytes(extra=extra))

    def test_startup_overrides_and_wrong_native_architecture_are_rejected(self):
        for name in (
            "Lib/site-packages/custom.pth",
            "python314._pth",
            "sitecustomize.py",
            "Lib/usercustomize.py",
            "pyvenv.cfg",
        ):
            with self.subTest(name=name), self.assertRaises(ReleaseValidationError):
                self.inspect(archive_bytes(extra=((name, b"unexpected"),)))
        with self.assertRaisesRegex(ReleaseValidationError, "selected PE machine"):
            self.inspect(archive_bytes(replace={"python.exe": image(0x14C)}))

    def test_arm64_python_requires_its_own_images_source_and_crt(self):
        arch = "arm64"
        crt = image(0x8664)
        expected = {"vcruntime140_1.dll": crt}
        with patch.object(source, "_ARM64_CRT_SHA256", hashlib.sha256(crt).hexdigest()):
            captured = self.inspect(
                archive_bytes(architecture=arch, replace=expected), architecture=arch
            )
            self.assertIn("python.exe", captured.native_images)
            for name in ("python.exe", "python314.dll", "DLLs/_sqlite3.pyd", "DLLs/helper.dll"):
                with (
                    self.subTest(name=name),
                    self.assertRaisesRegex(ReleaseValidationError, "selected PE machine"),
                ):
                    self.inspect(
                        archive_bytes(architecture=arch, replace=expected | {name: image(0x8664)}),
                        architecture=arch,
                    )
            with self.assertRaisesRegex(ReleaseValidationError, "CRT differs"):
                self.inspect(archive_bytes(architecture=arch), architecture=arch)
        self.path.write_bytes(archive_bytes())
        with self.assertRaisesRegex(ReleaseValidationError, "digest differs"):
            source.inspect_python_input(self.path, architecture=arch)
        with self.assertRaisesRegex(ReleaseValidationError, "exact native"):
            source.inspect_python_input(self.path, architecture="arm64ec")

    def test_identity_license_crc_and_bounded_expansion_are_required(self):
        for replacements in (
            {"__install__.json": b'{"schema":1,"schema":1}'},
            {"__install__.json": b"{}"},
            {"LICENSE.txt": b" "},
            {"python.exe": b"not executable"},
        ):
            with self.subTest(replacements=replacements), self.assertRaises(ReleaseValidationError):
                self.inspect(archive_bytes(replace=replacements))
        raw = bytearray(archive_bytes())
        offset = raw.index(b"PK\x01\x02") + 16
        raw[offset] ^= 1
        with self.assertRaisesRegex(ReleaseValidationError, "unreadable"):
            self.inspect(bytes(raw))
        with patch.object(source, "MAX_MEMBERS", 2), self.assertRaises(ReleaseValidationError):
            self.inspect(archive_bytes())
        with (
            patch.object(source, "MAX_EXPANDED_BYTES", 200),
            self.assertRaises(ReleaseValidationError),
        ):
            self.inspect(archive_bytes())
        with (
            patch.object(source, "MAX_MEMBER_BYTES", 100),
            self.assertRaises(ReleaseValidationError),
        ):
            self.inspect(archive_bytes())

    def test_only_exact_pip_template_data_may_contain_other_cpu_images(self):
        captured = self.inspect(
            archive_bytes(
                extra=(
                    ("Lib/site-packages/pip/_vendor/distlib/t32.exe", image(0x14C, 0x10B)),
                    ("Lib/site-packages/pip/_vendor/distlib/w64-arm.exe", image(0xAA64)),
                )
            )
        )
        self.assertIn("Lib/site-packages/pip/_vendor/distlib/t32.exe", captured.files)
        with self.assertRaises(ReleaseValidationError):
            self.inspect(archive_bytes(extra=(("DLLs/t32.exe", image(0x14C, 0x10B)),)))
