import hashlib
import io
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import python_archive, python_input


class LinuxPythonArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "python.tar.zst"
        self.runtime = self.root / "runtime"

    @staticmethod
    def entry(name, contents=b"payload", *, kind=tarfile.REGTYPE, target="", mode=0o644):
        member = tarfile.TarInfo("python/" + name)
        member.type, member.linkname, member.mode = kind, target, mode
        member.size = len(contents) if member.isfile() else 0
        return member, contents

    def write_archive(self, entries):
        with tarfile.open(self.archive, "w:zst") as archive:
            for member, contents in entries:
                archive.addfile(member, io.BytesIO(contents) if member.isfile() else None)
        self.enterContext(
            patch.object(
                python_input, "SOURCE_SHA256", hashlib.sha256(self.archive.read_bytes()).hexdigest()
            )
        )

    def extract(self):
        # Tiny fixtures have no case aliases; the dedicated check below exercises
        # refusal without needing a Linux filesystem for every adversarial case.
        with patch.object(python_archive, "require_case_sensitive"):
            python_archive.extract_runtime(self.archive, self.runtime)

    def test_only_runtime_is_extracted_with_private_modes_and_forward_relative_links(self):
        self.write_archive(
            [
                self.entry("build/never-run.py", b"raise RuntimeError()"),
                self.entry("install/bin/python", kind=tarfile.SYMTYPE, target="../lib/interpreter"),
                self.entry("install/lib/interpreter", b"exact binary", mode=0o755),
                self.entry("install/lib/data", b"exact data"),
            ]
        )
        self.extract()
        self.assertFalse((self.runtime / "build").exists())
        self.assertEqual((self.runtime / "bin/python").read_bytes(), b"exact binary")
        records = python_archive.runtime_inventory(self.runtime)
        self.assertEqual(records["bin/python"], {"link": "../lib/interpreter"})
        self.assertEqual(records["lib/interpreter"]["mode"], 0o700)
        self.assertEqual(records["lib/data"]["mode"], 0o600)
        self.assertEqual(stat.S_IMODE((self.runtime / "lib").stat().st_mode), 0o700)

    def test_case_aliasing_is_refused_and_probe_is_removed(self):
        with (
            patch.object(Path, "exists", return_value=True),
            self.assertRaisesRegex(ReleaseValidationError, "case-sensitive"),
        ):
            python_archive.require_case_sensitive(self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_changed_or_linked_archive_is_rejected_before_output_creation(self):
        self.write_archive([self.entry("install/bin/python", b"exact")])
        original = self.archive.read_bytes()
        self.archive.write_bytes(original + b"changed")
        with self.assertRaisesRegex(ReleaseValidationError, "digest"):
            self.extract()
        self.assertFalse(self.runtime.exists())
        saved = self.root / "original"
        saved.write_bytes(original)
        self.archive.unlink()
        self.archive.symlink_to(saved)
        with self.assertRaises(ReleaseValidationError):
            self.extract()
        self.assertFalse(self.runtime.exists())

    def test_unsafe_paths_links_modes_and_entry_types_are_rejected(self):
        cases = [
            [self.entry("install/../../escape")],
            [self.entry("install/a", kind=tarfile.SYMTYPE, target="/etc/passwd")],
            [self.entry("install/a", kind=tarfile.SYMTYPE, target="../../escape")],
            [self.entry("install/a", kind=tarfile.SYMTYPE, target="missing")],
            [
                self.entry("install/a", kind=tarfile.SYMTYPE, target="b"),
                self.entry("install/b", kind=tarfile.SYMTYPE, target="a"),
            ],
            [
                self.entry("install/a", kind=tarfile.SYMTYPE, target="b"),
                self.entry("install/b", kind=tarfile.SYMTYPE, target="../escape"),
            ],
            [
                self.entry("install/a", kind=tarfile.SYMTYPE, target="data"),
                self.entry("install/a/child"),
                self.entry("install/data"),
            ],
            [self.entry("install/a", kind=tarfile.LNKTYPE, target="python/install/b")],
            [self.entry("install/a", kind=tarfile.FIFOTYPE)],
            [self.entry("install/a", mode=0o4755)],
            [self.entry("install/a"), self.entry("install/a")],
        ]
        for index, entries in enumerate(cases):
            with self.subTest(index=index):
                self.runtime = self.root / str(index)
                self.write_archive(entries)
                with self.assertRaises(ReleaseValidationError):
                    self.extract()
        self.assertFalse((self.root / "escape").exists())

    def test_existing_output_is_not_reused(self):
        self.write_archive([self.entry("install/bin/python")])
        self.runtime.mkdir(mode=0o700)
        marker = self.runtime / "keep"
        marker.write_bytes(b"unchanged")
        with self.assertRaises(FileExistsError):
            self.extract()
        self.assertEqual(marker.read_bytes(), b"unchanged")

    def test_archive_member_and_unpacked_bounds_are_enforced(self):
        self.write_archive([self.entry("install/a", b"more than one byte")])
        for field in ("MAX_MEMBERS", "MAX_UNPACKED_BYTES"):
            with self.subTest(field=field):
                self.runtime = self.root / field
                with (
                    patch.object(python_input, field, 0),
                    self.assertRaisesRegex(ReleaseValidationError, "bounds"),
                ):
                    self.extract()

    def test_inventory_rejects_public_files_or_hardlinks(self):
        self.write_archive([self.entry("install/a")])
        self.extract()
        file = self.runtime / "a"
        file.chmod(0o644)
        with self.assertRaises(ReleaseValidationError):
            python_archive.runtime_inventory(self.runtime)
        file.chmod(0o600)
        (self.root / "outside-hardlink").hardlink_to(file)
        with self.assertRaises(ReleaseValidationError):
            python_archive.runtime_inventory(self.runtime)


if __name__ == "__main__":
    unittest.main()
