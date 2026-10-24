"""Archive transfer preserves required directories and refuses unsafe job inputs."""

import base64
import hashlib
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop.application import RELEASE_FILES
from tests.unit.release.web_shell_delivery.windows_build import test_inputs
from tests.unit.release.web_shell_delivery.windows_runtime.test_application_bundle import (
    prepared_fixture,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.delivery.payload import write_archive
from tools.web_shell.windows.pipeline import assemble, inputs


class AssemblyInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def archive(self, name, entries):
        path = self.root / name
        with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for entry, raw in entries:
                archive.writestr(entry, raw)
        return path, inputs.digest(path)

    def test_payload_writer_roundtrip_preserves_empty_tls_directory(self):
        path = self.root / "runtime.zip"
        contents = {"runtime/branespace-ca.d": None, "runtime/branespace-ca.pem": b"CA"}
        result = write_archive(contents, path)
        observed = assemble.capture_archive(path, result["sha256"])
        self.assertEqual(observed, {**contents, "runtime": None})
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_changed_job_hash_refuses_before_decompression(self):
        path, _sha = self.archive("changed.zip", [("file", b"content")])
        with patch.object(zipfile.ZipFile, "read") as read:
            with self.assertRaises(ReleaseValidationError):
                assemble.capture_archive(path, "b" * 64)
            read.assert_not_called()

    def test_path_aliases_traversal_links_and_directory_payloads_are_rejected(self):
        link = zipfile.ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        cases = (
            [("../outside", b"data")],
            [("File", b"one"), ("file", b"two")],
            [("file", b"one"), ("file/", b"")],
            [(link, b"target")],
            [("directory/", b"not empty")],
        )
        for index, entries in enumerate(cases):
            with self.subTest(index=index):
                path, sha = self.archive(str(index) + ".zip", entries)
                with patch.object(zipfile.ZipFile, "read") as read:
                    with self.assertRaises(ReleaseValidationError):
                        assemble.capture_archive(path, sha)
                    read.assert_not_called()

    def test_entry_and_expansion_bounds_apply_before_decompression(self):
        path, sha = self.archive("bounded.zip", [("one", b"1" * 300), ("two", b"2" * 300)])
        self.assertLess(path.stat().st_size, 500)
        for name, limit in (("MAX_ENTRIES", 1), ("MAX_FILE_BYTES", 299), ("MAX_TREE_BYTES", 500)):
            with (
                self.subTest(name=name),
                patch.object(assemble.tree, name, limit),
                patch.object(zipfile.ZipFile, "read") as read,
            ):
                with self.assertRaises(ReleaseValidationError):
                    assemble.capture_archive(path, sha)
                read.assert_not_called()

    def test_unproven_runtime_is_rejected_before_native_writes_or_execution(self):
        prepared, prepared_sha = self.archive("runtime.zip", [("runtime/python.exe", b"MZ")])
        release, release_sha = self.archive(
            "release.zip", [(name, b"unproven") for name in RELEASE_FILES.values()]
        )
        with (
            patch.object(assemble.tree, "write_tree") as write,
            patch.object(assemble.application_bundle, "assemble_application") as run,
            self.assertRaises(ReleaseValidationError),
        ):
            assemble.prepare(
                repository=self.root,
                core_commit="a" * 40,
                source_archive=self.root / "unused.zip",
                source_sha256="a" * 64,
                prepared_archive=prepared,
                prepared_sha256=prepared_sha,
                release_archive=release,
                release_sha256=release_sha,
                compatibility_sha256="sha256:" + hashlib.sha256(b"unproven").hexdigest(),
                output=self.root / "unused-output",
            )
        write.assert_not_called()
        run.assert_not_called()
        self.assertFalse((self.root / "unused-output").exists())

    def test_assembly_rejects_crossed_selection_before_native_writes(self):
        contents, release = prepared_fixture()
        prepared = self.root / "prepared.zip"
        prepared_claim = write_archive(contents, prepared)
        release_path = self.root / "release.zip"
        release_claim = write_archive(release, release_path)
        source, source_sha, _, _ = test_inputs.BuildInputTests().fixture(self.root)
        for owner, revision in (("chocolatey", 1), ("direct", 2)):
            with (
                self.subTest(owner=owner, revision=revision),
                patch.object(assemble.tree, "write_tree") as write,
                patch.object(assemble.application_bundle, "assemble_application") as run,
            ):
                with self.assertRaisesRegex(ReleaseValidationError, "Hosted input record"):
                    assemble.prepare(
                        repository=self.root,
                        core_commit=test_inputs.COMMIT,
                        source_archive=source,
                        source_sha256=source_sha,
                        prepared_archive=prepared,
                        prepared_sha256=prepared_claim["sha256"],
                        release_archive=release_path,
                        release_sha256=release_claim["sha256"],
                        compatibility_sha256="sha256:"
                        + hashlib.sha256(release["shell-compatibility.json"]).hexdigest(),
                        output=self.root / "unused",
                        installation_owner=owner,
                        revision=revision,
                    )
                write.assert_not_called()
                run.assert_not_called()


class SigningOutputTests(unittest.TestCase):
    def test_job_output_preserves_exact_manifest_bytes_and_trailing_newline(self):
        raw = b'{"schema":"fixture"}\n'
        digest = hashlib.sha256(raw).hexdigest()
        outputs = assemble.signing_outputs(raw, digest)
        self.assertEqual(base64.b64decode(outputs["manifest_base64"], validate=True), raw)
        self.assertEqual(outputs["manifest_sha256"], digest)
        self.assertNotIn("\n", outputs["manifest_base64"])

    def test_changed_missing_or_oversized_manifest_never_becomes_signing_input(self):
        for raw, digest in (
            (b"changed", hashlib.sha256(b"selected").hexdigest()),
            (b"", hashlib.sha256(b"").hexdigest()),
            (b"a" * 4097, hashlib.sha256(b"a" * 4097).hexdigest()),
            (b"selected", "invalid"),
        ):
            with self.subTest(raw_length=len(raw)), self.assertRaises(ReleaseValidationError):
                assemble.signing_outputs(raw, digest)
