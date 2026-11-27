"""Resource identities must survive deep Windows paths and alternate readers."""

import io
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import _artifact_digest
from branespace.data_layer.common.native_files import resources
from branespace.data_layer.sqlite.database import manager
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def inventory(root, prefix=""):
    result = {}
    for item in root.iterdir():
        if item.name == "__pycache__":
            continue
        name = prefix + item.name
        if item.is_dir():
            result.update(inventory(item, name + "/"))
        elif item.is_file():
            result[name] = item.read_bytes()
        else:
            raise AssertionError("Unreadable test resource")
    return result


class PackageResourceTests(unittest.TestCase):
    def test_windows_resource_addresses_keep_local_unc_and_extended_identity(self):
        for source, expected in (
            ("C:\\app\\pkg", "\\\\?\\C:\\app\\pkg"),
            ("C:/app/other/../pkg", "\\\\?\\C:\\app\\pkg"),
            ("\\\\server\\share\\pkg", "\\\\?\\UNC\\server\\share\\pkg"),
            ("\\\\?\\C:\\app\\pkg", "\\\\?\\C:\\app\\pkg"),
            ("\\\\?\\UNC\\server\\share\\pkg", "\\\\?\\UNC\\server\\share\\pkg"),
        ):
            with self.subTest(source=source):
                self.assertEqual(resources._windows_resource_name(source), expected)
        for source in ("pkg", "C:pkg", "\\pkg", "\\\\.\\pipe\\name"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                resources._windows_resource_name(source)

    def test_zip_reader_keeps_its_own_resources_and_artifact_digest(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("nested/0001_example.sql", "CREATE TABLE example(value TEXT);")
        with zipfile.ZipFile(stream) as archive:
            original = zipfile.Path(archive)
            with patch.object(resources, "_files", return_value=original):
                self.assertIs(resources.files("synthetic.reader"), original)
                self.assertEqual(
                    _artifact_digest(resources.files("synthetic.reader")),
                    _artifact_digest(original),
                )
                self.assertEqual(len(inventory(original)), 1)

    def test_unreadable_migration_or_artifact_entry_cannot_disappear_from_inventory(self):
        unknown = Mock(name="unreadable resource")
        unknown.name = "0001_unreadable.sql"
        unknown.is_dir.return_value = False
        unknown.is_file.return_value = False
        root = Mock()
        root.iterdir.side_effect = lambda: iter((unknown,))
        with self.assertRaises(manager.MigrationError):
            tuple(manager._migration_resources(root))
        with self.assertRaises(CoreStorageUnavailable):
            _artifact_digest(root)

    @unittest.skipUnless(os.name == "nt", "native Windows long-path I/O")
    def test_deep_native_paths_preserve_all_five_catalogs_and_storage_digests(self):
        engines = ("sqlite", "postgresql", "oracle", "mysql", "sqlserver")
        expected_migrations = manager.load_migrations()
        with tempfile.TemporaryDirectory() as temporary:
            plain = (
                Path(temporary).absolute()
                / ("long-application-" + "x" * 120)
                / ("candidate-" + "y" * 120)
            )
            extended = Path(resources._windows_resource_name(str(plain)))
            self.assertGreater(len(str(plain)), 260)
            extended.mkdir(parents=True)
            try:
                originals = {
                    "branespace.data_layer." + engine + ".migrations": resources.files(
                        "branespace.data_layer." + engine + ".migrations"
                    )
                    for engine in engines
                }
                for anchor, original in originals.items():
                    engine = anchor.split(".")[2]
                    payloads = inventory(original)
                    for name, content in payloads.items():
                        target = extended / engine / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(content)
                    with patch.object(resources, "_files", return_value=plain / engine):
                        actual = resources.files(anchor)
                        self.assertEqual(str(actual), str(extended / engine))
                        self.assertEqual(inventory(actual), payloads)
                        self.assertEqual(_artifact_digest(actual), _artifact_digest(original))
                        if engine == "sqlite":
                            self.assertEqual(manager.load_migrations(), expected_migrations)
                    self.assertTrue(any(name.endswith(".sql") for name in payloads))
            finally:
                shutil.rmtree(extended)
