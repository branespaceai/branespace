"""Application archive fidelity and release-selection refusal."""

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop.application import APP_SCHEMA
from branespace.app.runtime.web_shell.installed_core import canonical_json_bytes, sha256
from tests.unit.release.web_shell_delivery.windows_runtime.test_application_bundle import (
    prepared_fixture,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.delivery import payload
from tools.web_shell.windows.preparation import tree

from .test_python_input import image as pe_image


class ApplicationPayloadTests(unittest.TestCase):
    def test_archive_preserves_empty_directories_zero_length_files_and_nested_bytes(self):
        contents = {
            "runtime/branespace-ca.d": None,
            "runtime/Lib/site-packages/package/empty.py": b"",
            "runtime/Lib/site-packages/package/data.bin": bytes(range(256)) * 4096,
            "desktop.json": b"{}",
        }
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "application.zip"
            result = payload.write_archive(contents, target)
            self.assertEqual(result["files"], 3)
            self.assertEqual(result["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
            with zipfile.ZipFile(target) as archive:
                self.assertTrue(archive.getinfo("runtime/branespace-ca.d/").is_dir())
                self.assertEqual(archive.read("runtime/Lib/site-packages/package/empty.py"), b"")
                for name, raw in contents.items():
                    if raw is not None:
                        self.assertEqual(archive.read(name), raw)
                self.assertIsNone(archive.testzip())

    def test_path_aliases_and_file_directory_collisions_create_no_archive(self):
        for contents in (
            {"runtime/a": b"a", "Runtime/b": b"b"},
            {"runtime": b"a", "runtime/a": b"b"},
            {"../escape": b"a"},
            {"empty": None},
        ):
            with self.subTest(contents=contents), tempfile.TemporaryDirectory() as root:
                target = Path(root) / "application.zip"
                with self.assertRaises(ReleaseValidationError):
                    payload.write_archive(contents, target)
                self.assertFalse(target.exists())

    def test_existing_archive_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "application.zip"
            target.write_bytes(b"retained previous attempt")
            with self.assertRaises(FileExistsError):
                payload.write_archive({"file": b"new"}, target)
            self.assertEqual(target.read_bytes(), b"retained previous attempt")

    def fixture(self):
        prepared, release = prepared_fixture()
        expected = sha256(release["shell-compatibility.json"])
        return {
            **prepared,
            **{"release/" + name: raw for name, raw in release.items()},
            "desktop.json": canonical_json_bytes(
                {"schema": APP_SCHEMA, "compatibility_sha256": expected}
            ),
        }, expected

    def test_captured_application_matches_its_explicit_release(self):
        contents, expected = self.fixture()
        self.assertEqual(payload.validate_application(contents, expected), "0.1.0rc1")

    def test_changed_runtime_release_launcher_and_unexpected_file_are_refused(self):
        for name in ("runtime/python.exe", "bin/Branespace.exe", "release/core.whl", "extra.exe"):
            with self.subTest(name=name):
                contents, expected = self.fixture()
                contents[name] = b"changed"
                with self.assertRaises(ReleaseValidationError):
                    payload.validate_application(contents, expected)
        contents, expected = self.fixture()
        with self.assertRaises(ReleaseValidationError):
            payload.validate_application(contents, "sha256:" + "a" * 64)
        contents["desktop.json"] = json.dumps(
            {"schema": APP_SCHEMA, "compatibility_sha256": expected, "other": True}
        ).encode()
        with self.assertRaises(ReleaseValidationError):
            payload.validate_application(contents, expected)

    @unittest.skipUnless(sys.platform == "win32", "Native payload file custody required")
    def test_native_payload_writes_installer_larger_than_service_metadata_bound(self):
        contents, expected = self.fixture()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            application = root / "application"
            tree.write_tree(application, contents)
            image = pe_image() + b"native installer input" * 16384
            installer = root / "installer.exe"
            installer.write_bytes(image)
            with patch.object(payload.application_bundle, "verify_application") as verify:
                result = payload.prepare_payload(
                    application=application,
                    installer=installer,
                    installer_sha256=hashlib.sha256(image).hexdigest(),
                    expected_digest=expected,
                    workspace=root / "work",
                    output=root / "payload",
                )
                verify.assert_called_once()
            self.assertEqual((root / "payload/BranespaceInstaller.exe").read_bytes(), image)
            manifest = json.loads((root / "payload/payload.json").read_bytes())
            self.assertEqual(manifest["installer_bytes"], len(image))
            self.assertEqual(manifest["installer_sha256"], hashlib.sha256(image).hexdigest())
            self.assertTrue(result["catalog_signature_required"])
            self.assertFalse((root / "payload/payload.cat").exists())
