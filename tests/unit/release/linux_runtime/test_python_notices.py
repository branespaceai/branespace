import hashlib
import io
import json
import stat
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import python_input, python_notices


class LinuxPythonNoticeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.inputs = python_notices.NoticeInputs(
            self.root / "downloads.json", self.root / "zstd.tar.gz", self.root / "zlib-ng.tar.gz"
        )
        self.output = self.root / "capture"
        self.texts = {
            "zstd": {"LICENSE": b"Exact BSD source notice\n", "COPYING": b"Alternative GPL text\n"},
            "zlib-ng": {"LICENSE.md": b"Exact zlib source notice\n"},
        }

    def write_inputs(self, *, extra=(), omitted=(), override=None, manifest_change=None):
        specs = []
        manifest = {}
        for spec, path in zip(
            python_notices.SOURCES,
            (self.inputs.zstd_source, self.inputs.zlib_ng_source),
            strict=True,
        ):
            members = [
                (f"{spec.root}/{name}", text) for name, text in self.texts[spec.name].items()
            ]
            if spec.name == "zstd":
                members.extend(extra)
            with tarfile.open(path, "w:gz") as archive:
                for name, contents in members:
                    if name in omitted:
                        continue
                    if override is not None and name == override.name:
                        archive.addfile(override)
                        continue
                    member = tarfile.TarInfo(name)
                    member.size = len(contents)
                    archive.addfile(member, io.BytesIO(contents))
            contents = path.read_bytes()
            spec = replace(spec, size=len(contents), sha256=hashlib.sha256(contents).hexdigest())
            specs.append(spec)
            manifest[spec.name] = {
                "url": spec.url,
                "size": spec.size,
                "sha256": spec.sha256,
                "version": spec.version,
                "licenses": list(spec.license_ids),
                "license_file": f"LICENSE.{spec.name}.txt",
            }
        if manifest_change is not None:
            manifest_change(manifest)
        raw = json.dumps(manifest).encode()
        self.inputs.build_manifest.write_bytes(raw)
        self.enterContext(patch.object(python_notices, "SOURCES", tuple(specs)))
        self.enterContext(
            patch.object(python_notices, "MANIFEST_SHA256", hashlib.sha256(raw).hexdigest())
        )

    def write_python(self, *, conflicting_notice=False):
        metadata = {
            "version": "8",
            "target_triple": python_input.TARGET,
            "python_version": python_input.PYTHON_VERSION,
            "build_options": "pgo+lto",
            "python_exe": "install/bin/python3.14",
            "libpython_link_mode": "shared",
            "license_path": "licenses/LICENSE.cpython.txt",
            "crt_features": ["glibc-dynamic", "glibc-max-symbol-version:2.17)"],
            "build_info": {
                "core": {},
                "extensions": {
                    "_zstd": [{"license_paths": ["licenses/LICENSE.zstd.txt"]}],
                    "_tkinter": [{"license_paths": ["licenses/LICENSE.zlib-ng.txt"]}],
                },
            },
        }
        self.original_metadata = json.dumps(metadata).encode()
        members = [
            ("python/PYTHON.json", self.original_metadata),
            ("python/licenses/LICENSE.cpython.txt", b"Python notice\n"),
            ("python/install/bin/python3.14", b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b"\xb7\0"),
        ]
        if conflicting_notice:
            members.append(("python/licenses/LICENSE.zstd.txt", b"Different notice"))
        path = self.root / "python.tar.zst"
        with tarfile.open(path, "w:zst") as archive:
            for name, contents in members:
                member = tarfile.TarInfo(name)
                member.size = len(contents)
                archive.addfile(member, io.BytesIO(contents))
        self.enterContext(
            patch.object(
                python_input, "SOURCE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
            )
        )
        return path

    def test_exact_notices_and_provenance_are_retained_without_executing_source(self):
        root = python_notices.SOURCES[0].root
        self.write_inputs(extra=[(f"{root}/build.py", b"raise RuntimeError('never execute')")])
        supplement = python_notices.inspect_source_notices(self.inputs)
        self.assertEqual(supplement.manifest, self.inputs.build_manifest.read_bytes())
        self.assertEqual(
            supplement.licenses,
            {
                "licenses/LICENSE.zstd.txt": self.texts["zstd"]["LICENSE"],
                "licenses/LICENSE.zstd.COPYING.txt": self.texts["zstd"]["COPYING"],
                "licenses/LICENSE.zlib-ng.txt": self.texts["zlib-ng"]["LICENSE.md"],
            },
        )
        self.assertFalse(supplement.report["license_policy_approved"])
        zstd = supplement.report["components"]["zstd"]
        self.assertEqual(zstd["licenses"], ["BSD-3-Clause"])
        self.assertEqual(
            zstd["sha256"], hashlib.sha256(self.inputs.zstd_source.read_bytes()).hexdigest()
        )
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_changed_build_manifest_is_rejected(self):
        self.write_inputs()
        with self.inputs.build_manifest.open("ab") as stream:
            stream.write(b" ")
        with self.assertRaisesRegex(ReleaseValidationError, "exact source pin"):
            python_notices.inspect_source_notices(self.inputs)

    def test_changed_source_is_rejected_even_when_size_is_unchanged(self):
        self.write_inputs()
        raw = bytearray(self.inputs.zstd_source.read_bytes())
        raw[-1] ^= 1
        self.inputs.zstd_source.write_bytes(raw)
        with self.assertRaisesRegex(ReleaseValidationError, "source differs"):
            python_notices.inspect_source_notices(self.inputs)

    def test_manifest_must_agree_with_component_identity_and_license_declaration(self):
        for field, value in (
            ("version", "999"),
            ("url", "https://other.invalid"),
            ("licenses", ["GPL-2.0"]),
            ("license_file", "../../outside"),
        ):
            with self.subTest(field=field):
                self.write_inputs(
                    manifest_change=lambda manifest, field=field, value=value: manifest[
                        "zstd"
                    ].update({field: value})
                )
                with self.assertRaisesRegex(ReleaseValidationError, "pinned build manifest"):
                    python_notices.inspect_source_notices(self.inputs)

    def test_duplicate_manifest_key_is_rejected(self):
        self.write_inputs()
        raw = self.inputs.build_manifest.read_bytes().replace(
            b'"version": "1.5.7"', b'"version": "1", "version": "1.5.7"'
        )
        self.inputs.build_manifest.write_bytes(raw)
        with (
            patch.object(python_notices, "MANIFEST_SHA256", hashlib.sha256(raw).hexdigest()),
            self.assertRaisesRegex(ReleaseValidationError, "unique-key"),
        ):
            python_notices.inspect_source_notices(self.inputs)

    def test_expected_source_notice_cannot_be_missing(self):
        self.write_inputs(omitted=[f"{python_notices.SOURCES[0].root}/COPYING"])
        with self.assertRaisesRegex(ReleaseValidationError, "lacks an expected notice"):
            python_notices.inspect_source_notices(self.inputs)

    def test_notice_links_are_rejected(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(kind=kind):
                member = tarfile.TarInfo(f"{python_notices.SOURCES[0].root}/LICENSE")
                member.type = kind
                member.linkname = "COPYING"
                self.write_inputs(override=member)
                with self.assertRaises(ReleaseValidationError):
                    python_notices.inspect_source_notices(self.inputs)

    def test_notices_must_be_bounded_nonempty_utf8_text(self):
        for contents in (
            b"",
            b"\0binary",
            b"\xff",
            b" " * 10,
            b"x" * (python_notices.MAX_NOTICE_BYTES + 1),
        ):
            with self.subTest(contents=contents[:10]):
                self.texts["zstd"]["LICENSE"] = contents
                self.write_inputs()
                with self.assertRaises(ReleaseValidationError):
                    python_notices.inspect_source_notices(self.inputs)

    def test_traversal_noncanonical_and_repeated_entries_are_rejected(self):
        root = python_notices.SOURCES[0].root
        for name in (f"{root}/../escape", f"/{root}/file", f"{root}//file", f"{root}/LICENSE"):
            with self.subTest(name=name):
                self.write_inputs(extra=[(name, b"bad entry")])
                with self.assertRaisesRegex(ReleaseValidationError, "noncanonical"):
                    python_notices.inspect_source_notices(self.inputs)

    def test_source_expansion_is_bounded(self):
        self.write_inputs()
        with (
            patch.object(python_notices, "MAX_UNPACKED_BYTES", 1),
            self.assertRaisesRegex(ReleaseValidationError, "bounds"),
        ):
            python_notices.inspect_source_notices(self.inputs)

    def test_linked_input_file_is_rejected(self):
        self.write_inputs()
        original = self.root / "original.tar.gz"
        self.inputs.zstd_source.rename(original)
        self.inputs.zstd_source.symlink_to(original)
        with self.assertRaises(ReleaseValidationError):
            python_notices.inspect_source_notices(self.inputs)

    def test_supplement_closes_notice_gap_but_preserves_unrelated_crt_blocker(self):
        self.write_inputs()
        archive = self.write_python()
        report = python_input.capture_python_input(archive, self.output, notice_inputs=self.inputs)
        self.assertEqual(
            [item["code"] for item in report["blockers"]], ["unrecognized_crt_declaration"]
        )
        self.assertIsNone(report["declared_glibc_floor"])
        self.assertFalse(report["publication_eligible"])
        self.assertFalse(report["release_qualified"])
        self.assertEqual(report["archive_license_paths"], ["licenses/LICENSE.cpython.txt"])
        self.assertEqual((self.output / "PYTHON.json").read_bytes(), self.original_metadata)
        self.assertEqual(
            (self.output / "upstream-downloads.json").read_bytes(),
            self.inputs.build_manifest.read_bytes(),
        )
        self.assertEqual(
            stat.S_IMODE((self.output / "upstream-downloads.json").stat().st_mode), 0o600
        )
        self.assertEqual(
            (self.output / "licenses/LICENSE.zstd.txt").read_bytes(), self.texts["zstd"]["LICENSE"]
        )

    def test_supplement_never_replaces_a_conflicting_archive_notice(self):
        self.write_inputs()
        archive = self.write_python(conflicting_notice=True)
        with self.assertRaisesRegex(ReleaseValidationError, "conflicts"):
            python_input.capture_python_input(archive, self.output, notice_inputs=self.inputs)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
