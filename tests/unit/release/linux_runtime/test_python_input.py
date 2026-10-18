import hashlib
import io
import json
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import python_input


class LinuxPythonInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.root / "python.tar.zst"
        self.output = self.root / "capture"
        self.metadata = {
            "version": "8",
            "target_triple": python_input.TARGET,
            "python_version": python_input.PYTHON_VERSION,
            "build_options": "pgo+lto",
            "python_exe": "install/bin/python3.14",
            "libpython_link_mode": "shared",
            "license_path": "licenses/LICENSE.cpython.txt",
            "crt_features": ["glibc-dynamic", "glibc-max-symbol-version:2.17"],
            "build_info": {
                "core": {},
                "extensions": {"_ssl": [{"license_paths": ["licenses/LICENSE.ssl.txt"]}]},
            },
        }

    def write_archive(self, *, extra=(), omitted=(), metadata_bytes=None, machine=183):
        elf = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + machine.to_bytes(2, "little")
        members = [
            ("python/PYTHON.json", metadata_bytes or json.dumps(self.metadata).encode()),
            ("python/install/bin/python3.14", elf),
            ("python/licenses/LICENSE.cpython.txt", b"Exact CPython notice\n"),
            ("python/licenses/LICENSE.ssl.txt", b"Exact dependency notice\n"),
            *extra,
        ]
        with tarfile.open(self.archive, mode="w:zst") as stream:
            for name, contents in members:
                if name in omitted:
                    continue
                member = tarfile.TarInfo(name)
                if isinstance(contents, tarfile.TarInfo):
                    stream.addfile(contents)
                else:
                    member.size = len(contents)
                    stream.addfile(member, io.BytesIO(contents))
        self.enterContext(
            patch.object(
                python_input, "SOURCE_SHA256", hashlib.sha256(self.archive.read_bytes()).hexdigest()
            )
        )

    def test_exact_provenance_is_retained_without_extracting_runtime_or_build_files(self):
        self.write_archive(extra=[("python/build/untrusted-script.py", b"raise RuntimeError()")])
        report = python_input.capture_python_input(self.archive, self.output)
        self.assertEqual(report["blockers"], [])
        self.assertFalse(report["release_qualified"])
        self.assertFalse(report["publication_eligible"])
        self.assertEqual(report["declared_glibc_floor"], "2.17")
        self.assertEqual(report["elf_architecture_ids"], [183])
        self.assertEqual(report["elf_image_count"], 1)
        self.assertEqual(json.loads((self.output / "PYTHON.json").read_bytes()), self.metadata)
        self.assertEqual(
            (self.output / "licenses/LICENSE.ssl.txt").read_bytes(), b"Exact dependency notice\n"
        )
        self.assertEqual(
            {p.name for p in self.output.iterdir()}, {"PYTHON.json", "inspection.json", "licenses"}
        )
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.output / "PYTHON.json").stat().st_mode), 0o600)

    def test_explicit_x86_64_input_retains_its_own_source_and_native_identity(self):
        self.metadata["target_triple"] = python_input.X86_64_TARGET
        self.write_archive(machine=62)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with patch.object(python_input, "X86_64_SOURCE_SHA256", digest):
            report = python_input.capture_python_input(
                self.archive, self.output, architecture="x86_64"
            )
        self.assertEqual(report["architecture"], "x86_64")
        self.assertEqual(report["target"], python_input.X86_64_TARGET)
        self.assertEqual(report["source"]["url"], python_input.X86_64_SOURCE_URL)
        self.assertEqual(report["elf_architecture_ids"], [62])
        self.assertEqual(report["blockers"], [])
        with self.assertRaisesRegex(ReleaseValidationError, "identity"):
            python_input.inspect_python_input(self.archive)

    def test_x86_64_selection_requires_its_pin_and_matching_elf(self):
        self.metadata["target_triple"] = python_input.X86_64_TARGET
        self.write_archive(machine=183)
        with self.assertRaisesRegex(ReleaseValidationError, "digest"):
            python_input.inspect_python_input(self.archive, architecture="x86_64")
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with patch.object(python_input, "X86_64_SOURCE_SHA256", digest):
            report = python_input.inspect_python_input(self.archive, architecture="x86_64").report
        self.assertIn({"code": "native_architecture_mismatch"}, report["blockers"])

    def test_unknown_architecture_is_rejected_before_reading_an_archive(self):
        with self.assertRaisesRegex(ReleaseValidationError, "architecture"):
            python_input.capture_python_input(self.archive, self.output, architecture="x86_64_v3")
        self.assertFalse(self.output.exists())

    def test_changed_archive_fails_before_capturing_anything(self):
        self.write_archive()
        with self.archive.open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(ReleaseValidationError, "digest"):
            python_input.capture_python_input(self.archive, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_declared_license_is_a_preserved_blocker(self):
        self.write_archive(omitted=["python/licenses/LICENSE.ssl.txt"])
        report = python_input.capture_python_input(self.archive, self.output)
        self.assertEqual(
            report["blockers"],
            [{"code": "declared_license_text_missing", "paths": ["licenses/LICENSE.ssl.txt"]}],
        )
        self.assertFalse((self.output / "licenses/LICENSE.ssl.txt").exists())

    def test_malformed_upstream_glibc_claim_is_not_silently_repaired(self):
        self.metadata["crt_features"][1] += ")"
        self.write_archive()
        report = python_input.inspect_python_input(self.archive).report
        self.assertIsNone(report["declared_glibc_floor"])
        self.assertEqual(
            report["blockers"],
            [{"code": "unrecognized_crt_declaration", "values": self.metadata["crt_features"]}],
        )

    def test_duplicate_or_extra_crt_claim_is_not_a_supported_floor(self):
        for feature in ("glibc-dynamic", "unknown-feature"):
            with self.subTest(feature=feature):
                self.metadata["crt_features"] = [
                    "glibc-dynamic",
                    "glibc-max-symbol-version:2.17",
                    feature,
                ]
                self.write_archive()
                self.assertIsNone(
                    python_input.inspect_python_input(self.archive).report["declared_glibc_floor"]
                )

    def test_mismatched_elf_machine_cannot_pass_on_metadata_alone(self):
        self.write_archive(machine=62)
        self.assertIn(
            {"code": "native_architecture_mismatch"},
            python_input.inspect_python_input(self.archive).report["blockers"],
        )

    def test_missing_interpreter_is_a_native_architecture_blocker(self):
        self.write_archive(omitted=["python/install/bin/python3.14"])
        self.assertIn(
            {"code": "native_architecture_mismatch"},
            python_input.inspect_python_input(self.archive).report["blockers"],
        )

    def test_wrong_target_and_build_variants_are_rejected(self):
        for key, value in (
            ("target_triple", "x86_64-unknown-linux-gnu"),
            ("build_options", "freethreaded+pgo+lto"),
        ):
            with self.subTest(key=key):
                original = self.metadata[key]
                self.metadata[key] = value
                self.write_archive()
                with self.assertRaisesRegex(ReleaseValidationError, "identity"):
                    python_input.inspect_python_input(self.archive)
                self.metadata[key] = original

    def test_duplicate_json_key_is_rejected(self):
        raw = (
            json.dumps(self.metadata)
            .encode()
            .replace(b'"version": "8"', b'"version": "7", "version": "8"')
        )
        self.write_archive(metadata_bytes=raw)
        with self.assertRaisesRegex(ReleaseValidationError, "unique-key"):
            python_input.inspect_python_input(self.archive)

    def test_license_reference_cannot_escape_capture(self):
        self.metadata["license_path"] = "licenses/../../outside.txt"
        self.write_archive()
        with self.assertRaisesRegex(ReleaseValidationError, "license references"):
            python_input.inspect_python_input(self.archive)

    def test_non_string_primary_license_is_a_validation_error(self):
        self.metadata["license_path"] = ["licenses/LICENSE.cpython.txt"]
        self.write_archive()
        with self.assertRaises(ReleaseValidationError):
            python_input.inspect_python_input(self.archive)

    def test_path_traversal_and_duplicate_members_are_rejected(self):
        for name in (
            "python/../outside",
            "/python/outside",
            "python//outside",
            "python/PYTHON.json",
        ):
            with self.subTest(name=name):
                self.write_archive(extra=[(name, b"not extracted")])
                with self.assertRaises(ReleaseValidationError):
                    python_input.capture_python_input(self.archive, self.output)
                self.assertFalse(self.output.exists())

    def test_symlink_is_not_accepted_as_a_license_text(self):
        link = tarfile.TarInfo("python/licenses/LICENSE.ssl.txt")
        link.type = tarfile.SYMTYPE
        link.linkname = "LICENSE.cpython.txt"
        self.write_archive(omitted=[link.name])
        # Put a distinct declared license symlink beside the regular corpus.
        self.metadata["build_info"]["extensions"]["_ssl"][0]["license_paths"] = [
            "licenses/LICENSE.link.txt"
        ]
        link.name = "python/licenses/LICENSE.link.txt"
        self.write_archive(extra=[(link.name, link)])
        with self.assertRaisesRegex(ReleaseValidationError, "regular file"):
            python_input.inspect_python_input(self.archive)

    def test_hard_link_and_size_limit_are_rejected(self):
        link = tarfile.TarInfo("python/install/alias")
        link.type = tarfile.LNKTYPE
        link.linkname = "python/install/bin/python3.14"
        self.write_archive(extra=[(link.name, link)])
        with self.assertRaisesRegex(ReleaseValidationError, "unsupported entry"):
            python_input.inspect_python_input(self.archive)
        self.write_archive()
        with (
            patch.object(python_input, "MAX_UNPACKED_BYTES", 10),
            self.assertRaisesRegex(ReleaseValidationError, "bounds"),
        ):
            python_input.inspect_python_input(self.archive)

    def test_capture_never_overwrites_an_existing_output_or_follows_output_link(self):
        self.write_archive()
        self.output.mkdir()
        sentinel = self.output / "sentinel"
        sentinel.write_text("keep")
        with self.assertRaises(FileExistsError):
            python_input.capture_python_input(self.archive, self.output)
        self.assertEqual(sentinel.read_text(), "keep")
        linked = self.root / "linked"
        linked.symlink_to(self.output, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            python_input.capture_python_input(self.archive, linked)
        self.assertEqual(sentinel.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
