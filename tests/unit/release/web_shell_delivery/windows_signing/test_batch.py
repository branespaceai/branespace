"""Exercise the offline signing batch with ordinary files and synthetic returns."""

import hashlib
import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.signing import batch


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BatchTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.source = self.root / "originals"
        self.inputs = self.root / "stage" / "files"
        self.returned = self.root / "returned"
        self.review = self.root / "review"
        self.plan = self.root / "selection.json"
        self.source.mkdir()
        self.returned.mkdir()
        self.rows = []
        for arch in ("x64", "arm64"):
            self.add_file(
                f"{arch}-script", "install.ps1", f"{arch}-install.ps1", f"# {arch}\n".encode()
            )

    def add_file(self, role, file, alias, body):
        (self.source / role).mkdir()
        (self.source / role / file).write_bytes(body)
        self.rows.append(
            {"role": role, "file": file, "alias": alias, "sha256": sha256(body), "bytes": len(body)}
        )

    def selection(self, rows=None):
        raw = json.dumps(self.rows if rows is None else rows).encode()
        self.plan.write_bytes(raw)
        return batch.load_selection(self.plan, sha256(raw))

    def prepared(self):
        entries = self.selection()
        batch.prepare(entries, self.source, self.inputs.parent)
        return entries

    def simulate_return(self):
        for row in self.rows:
            data = (self.inputs / row["alias"]).read_bytes()
            (self.returned / row["alias"]).write_bytes(data + b"synthetic provider bytes")

    def test_cli_maps_equal_basenames_to_their_roles_without_signing(self):
        binary = bytes(range(256)) + b"\x00\r\n\x1a\xff"
        self.add_file("direct-catalog", "payload.cat", "x64.cat", binary)
        self.add_file("arm-catalog", "payload.cat", "arm.cat", binary[::-1])
        self.add_file("package", "branespace.1.nupkg", "community.nupkg", b"PK" + binary)
        self.selection()
        command = [
            sys.executable,
            "-B",
            "-m",
            "tools.web_shell.windows.signing.batch",
            "--selection",
            str(self.plan),
            "--sha256",
            sha256(self.plan.read_bytes()),
        ]
        subprocess.run(
            [*command, "prepare", "--source", self.source, "--output", self.inputs.parent],
            check=True,
        )
        subprocess.run([*command, "check", "--inputs", self.inputs], check=True)
        self.simulate_return()
        result = subprocess.run(
            [
                *command,
                "restore",
                "--inputs",
                self.inputs,
                "--returned",
                self.returned,
                "--output",
                self.review,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        report = json.loads(result.stdout)
        self.assertEqual(len(report), len(self.rows))
        for item, row in zip(report, self.rows, strict=True):
            original = (self.source / row["role"] / row["file"]).read_bytes()
            restored = (self.review / "files" / row["role"] / row["file"]).read_bytes()
            self.assertEqual((self.inputs / row["alias"]).read_bytes(), original)
            self.assertEqual(restored, original + b"synthetic provider bytes")
            self.assertEqual(
                item,
                {
                    "role": row["role"],
                    "file": row["file"],
                    "alias": row["alias"],
                    "unsigned_sha256": row["sha256"],
                    "returned_sha256": sha256(restored),
                },
            )

    def test_changed_selection_and_duplicate_fields_are_refused(self):
        self.selection()
        with self.assertRaises(ValueError):
            batch.load_selection(self.plan, "0" * 64)
        raw = self.plan.read_bytes().replace(b'"role":', b'"role": "other", "role":', 1)
        self.plan.write_bytes(raw)
        with self.assertRaises(ValueError):
            batch.load_selection(self.plan, sha256(raw))

    def test_unsafe_names_case_collisions_formats_sizes_and_bounds_are_refused(self):
        for field, value in (
            ("role", "X64-SCRIPT"),
            ("alias", "X64-install.ps1"),
            ("role", ".."),
            ("file", "../install.ps1"),
            ("role", "NUL"),
            ("file", "CON.ps1"),
            ("file", "C:\\folder\\file.ps1"),
            ("alias", "x64.ps1:hidden"),
            ("role", "bad."),
            ("alias", "arm.cat"),
            ("file", "file.txt"),
            ("sha256", "incomplete"),
            ("bytes", True),
            ("bytes", 0),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.selection([self.rows[0], self.rows[1] | {field: value}])
        for rows in ([], self.rows * 51, [{"role": "x64"}]):
            with self.subTest(count=len(rows)), self.assertRaises(ValueError):
                self.selection(rows)

    def test_changed_or_missing_last_source_never_exposes_partial_stage(self):
        entries = self.selection()
        file = self.source / entries[-1].role / entries[-1].file
        file.write_bytes(b"X" * file.stat().st_size)
        with self.assertRaises(ValueError):
            batch.prepare(entries, self.source, self.inputs.parent)
        self.assertFalse(self.inputs.parent.exists())
        file.unlink()
        with self.assertRaises(FileNotFoundError):
            batch.prepare(entries, self.source, self.inputs.parent)
        self.assertFalse(self.inputs.parent.exists())

    def test_input_set_rejects_missing_extra_and_changed_selected_files(self):
        entries = self.prepared()
        item = self.inputs / entries[0].alias
        data = item.read_bytes()
        extra = self.inputs / ".unexpected"
        extra.write_bytes(b"extra")
        with self.assertRaises(ValueError):
            batch.check(entries, self.inputs)
        extra.unlink()
        item.unlink()
        with self.assertRaises(ValueError):
            batch.check(entries, self.inputs)
        item.write_bytes(b"X" * len(data))
        with self.assertRaises(ValueError):
            batch.check(entries, self.inputs)

    def test_return_requires_exact_set_and_refuses_plain_or_duplicate_outputs(self):
        entries = self.prepared()
        self.simulate_return()
        first, second = (self.returned / e.alias for e in entries)
        second.unlink()
        with self.assertRaises(ValueError):
            batch.restore(entries, self.inputs, self.returned, self.review)
        for body in ((self.inputs / entries[0].alias).read_bytes(), first.read_bytes()):
            second.write_bytes(body)
            with self.assertRaises(ValueError):
                batch.restore(entries, self.inputs, self.returned, self.review)
        self.simulate_return()
        (self.returned / "extra.ps1").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            batch.restore(entries, self.inputs, self.returned, self.review)
        self.assertFalse(self.review.exists())
        (self.returned / "extra.ps1").unlink()
        read = batch._read
        edited = False

        def change_after_capture(path, **options):
            nonlocal edited
            data = read(path, **options)
            if path == first and not edited:
                first.write_bytes(data + b"changed")
                edited = True
            return data

        with (
            patch.object(batch, "_read", side_effect=change_after_capture),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            batch.restore(entries, self.inputs, self.returned, self.review)
        self.assertFalse(self.review.exists())

    def test_source_links_parent_links_and_provider_links_are_refused(self):
        entries = self.prepared()
        original_dir = self.source / entries[0].role
        moved = self.root / "elsewhere"
        lstat = Path.lstat

        def reparse(path):
            status = lstat(path)
            if path == original_dir:
                return SimpleNamespace(
                    st_mode=status.st_mode,
                    st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                )
            return status

        with patch.object(Path, "lstat", reparse), self.assertRaisesRegex(ValueError, "reparse"):
            batch.prepare(entries, self.source, self.root / "reparse-stage")
        original_dir.rename(moved)
        try:
            original_dir.symlink_to(moved, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Creating a test symlink requires OS permission: {exc}")
        with self.assertRaises(ValueError):
            batch.prepare(entries, self.source, self.root / "second-stage")
        item = self.inputs / entries[0].alias
        item.unlink()
        item.symlink_to(moved / entries[0].file)
        with self.assertRaises(ValueError):
            batch.check(entries, self.inputs)
        item.unlink()
        os.link(moved / entries[0].file, item)
        with self.assertRaises(ValueError):
            batch.check(entries, self.inputs)
        item.unlink()
        item.write_bytes((moved / entries[0].file).read_bytes())
        self.simulate_return()
        output = self.returned / entries[0].alias
        output.unlink()
        output.symlink_to(moved / entries[0].file)
        with self.assertRaises(ValueError):
            batch.restore(entries, self.inputs, self.returned, self.review)
        self.assertFalse(self.review.exists())

    def test_existing_or_nested_destination_remains_untouched(self):
        entries = self.prepared()
        marker = self.inputs.parent / "keep"
        marker.write_bytes(b"original")
        with self.assertRaises(ReleaseValidationError):
            batch.prepare(entries, self.source, self.inputs.parent)
        self.assertEqual(marker.read_bytes(), b"original")
        with self.assertRaises(ReleaseValidationError):
            batch.prepare(entries, self.source, self.source / "nested")
        self.assertFalse((self.source / "nested").exists())
