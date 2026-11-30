"""Native Windows custody for authenticated packages and retained metadata."""

import concurrent.futures
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest, source_path_for_io
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.registry_acquisition.archive import package_bytes
from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.runtime.registry_acquisition.profile import AcquisitionRejected, digest
from branespace.bootstrap.home.paths import ensure_home
from tests.unit.app.services.registry_acquisition.repository_fixture import example_package


@unittest.skipUnless(sys.platform == "win32", "requires native Windows NTFS custody")
class NativeWindowsPackageCustodyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = ensure_home(Path(self.temporary.name) / "home")
        self.custody = PackageCustody(self.home)
        self.raw, self.release, self.contents = example_package()

    def test_metadata_exact_readback_restart_and_changed_bytes_rejected(self):
        raw = b"retained metadata\r\n\x1a\x00"
        digest = self.custody.put_blob(raw)
        self.assertEqual(PackageCustody(self.home).blob(digest, len(raw)), raw)
        self.assertEqual(self.custody.put_blob(raw), digest)
        (self.custody.root / "metadata" / digest).write_bytes(b"changed")
        with self.assertRaises(AcquisitionRejected):
            self.custody.blob(digest, len(raw))
        with self.assertRaises(AcquisitionRejected):
            self.custody.put_blob(raw)

    def test_deep_verified_manifest_retains_ordinary_discovery_and_activation_paths(self):
        parent = Path(self.temporary.name).resolve() / "deep"
        while len(str(parent)) < 150:
            parent /= "windows-discovery-long-path"
        parent.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, source_path_for_io(parent))
        custody = PackageCustody(ensure_home(parent / "home"))
        root = custody.materialize(self.raw, self.release)
        manifest_path = root / self.release["pluginId"] / "plugin.json"
        self.assertGreater(len(str(manifest_path)), 260)
        custody.verify_tree(self.release)
        discovery = discover_source_plugins((root,))
        self.assertEqual(discovery.errors, ())
        (record,) = discovery.records
        self.assertEqual(
            (record.source_root, record.manifest_path), (str(root), str(manifest_path))
        )
        self.assertEqual(load_plugin_manifest(record.manifest_path).id, self.release["pluginId"])
        (candidate,) = discover_activation_manifest_candidates(discovery)
        self.assertEqual(candidate.manifest_path, str(manifest_path))
        self.assertIsNone(candidate.validation_error)

    def test_extended_manifest_io_only_addresses_ordinary_local_drive_paths(self):
        safe = Path(r"C:\ordinary\plugin.json")
        self.assertEqual(str(source_path_for_io(safe)), "\\\\?\\" + str(safe))
        for value in (
            r"\\server\share\plugin.json",
            r"\\.\C:\plugin.json",
            r"\\?\GLOBALROOT\Device\HarddiskVolume1\plugin.json",
            r"C:relative\plugin.json",
            r"C:\parent\..\plugin.json",
            r"C:\source\plugin.json:stream",
            r"C:\source\CON.txt",
            r"C:\source\name.",
            "C:\\source\\name ",
        ):
            with self.subTest(value=value):
                self.assertEqual(source_path_for_io(Path(value)), Path(value))

    def test_home_alias_uses_discovery_spelling_and_rejects_identity_change(self):
        self.assertEqual(
            self.custody.root, self.home.resolve(strict=True) / "data" / "registry-acquisition"
        )
        other = ensure_home(Path(self.temporary.name) / "other")
        with (
            patch.object(Path, "resolve", return_value=other),
            self.assertRaises(AcquisitionRejected),
        ):
            PackageCustody(self.home)

    def test_package_materialization_restart_and_unexpected_path_rejected(self):
        root = self.custody.materialize(self.raw, self.release)
        self.assertEqual(PackageCustody(self.home).materialize(self.raw, self.release), root)
        plugin = root / self.release["pluginId"]
        for name, raw in self.contents.items():
            self.assertEqual((plugin / name).read_bytes(), raw)
        (plugin / "extra.txt").write_bytes(b"unexpected")
        with self.assertRaises(AcquisitionRejected):
            self.custody.verify_tree(self.release)

    def test_concurrent_publish_keeps_exact_content_addressed_tree(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(PackageCustody(self.home).materialize, self.raw, self.release)
                for _ in range(2)
            ]
            roots = [future.result(timeout=10) for future in futures]
        self.assertEqual(roots[0], roots[1])
        self.custody.verify_tree(self.release)

    def test_metadata_hardlink_and_named_stream_are_rejected(self):
        for attack in ("link", "stream"):
            with self.subTest(attack=attack):
                digest = self.custody.put_blob(attack.encode())
                target = self.custody.root / "metadata" / digest
                if attack == "link":
                    os.link(target, Path(self.temporary.name) / "hardlink")
                else:
                    Path(str(target) + ":extra").write_bytes(b"hidden")
                with self.assertRaises(AcquisitionRejected):
                    self.custody.blob(digest, 100)

    def test_uncertain_publication_preserves_bytes_without_retry(self):
        from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

        original = WindowsArtifactApi.publish
        calls = []

        def uncertain(api, handle, parent, name):
            result = original(api, handle, parent, name)
            calls.append(result)
            raise OSError("lost publication acknowledgement")

        with (
            patch.object(WindowsArtifactApi, "publish", uncertain),
            self.assertRaises(AcquisitionRejected),
        ):
            self.custody.materialize(self.raw, self.release)
        self.assertEqual(calls, [True])
        # Explicit readback after the failed call establishes the stored tree.
        self.custody.verify_tree(self.release)

    def test_inherited_data_acl_is_rejected_before_cache_creation(self):
        inherited = Path(self.temporary.name) / "inherited"
        (inherited / "data").mkdir(parents=True)
        with self.assertRaises(AcquisitionRejected):
            PackageCustody(inherited).put_blob(b"must not be written")
        self.assertEqual(tuple((inherited / "data").iterdir()), ())

    def test_junction_is_rejected_before_target_mutation(self):
        target = Path(self.temporary.name) / "target"
        target.mkdir()
        junction = self.custody.root
        command = Path(os.environ["SYSTEMROOT"]) / "System32/cmd.exe"
        result = subprocess.run(
            [str(command), "/d", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True,
            timeout=3,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        try:
            with self.assertRaises(AcquisitionRejected):
                self.custody.put_blob(b"must not be written")
            self.assertEqual(tuple(target.iterdir()), ())
        finally:
            junction.rmdir()

    def test_native_names_are_rejected_before_cache_creation(self):
        for extra in ({"NUL.txt": b"x"}, {"bad.": b"x"}, {"A/x": b"x", "a/y": b"y"}):
            with self.subTest(names=tuple(extra)):
                contents = self.contents | extra
                raw = package_bytes(contents)
                release = self.release | {
                    "package": {"sha256": digest(raw), "sizeBytes": len(raw)},
                    "files": [
                        {"path": name, "sizeBytes": len(value), "sha256": digest(value)}
                        for name, value in sorted(contents.items())
                    ],
                }
                with self.assertRaises(AcquisitionRejected):
                    self.custody.materialize(raw, release)
                self.assertFalse(self.custody.root.exists())


if __name__ == "__main__":
    unittest.main()
