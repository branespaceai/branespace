from __future__ import annotations

import http.client
import os
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from .shell_asset_fixture import runtime, write_fixture


class _AssetFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.root = self.base / "assets with spaces ž"
        self.manifest = write_fixture(self.root)
        self.contract = runtime("_web_shell_artifact")

    def open_assets(self):
        assets = self.contract.ArtifactAssets.open(self.root)
        self.addCleanup(assets.close)
        return assets


class ShellAssetCustodyTests(_AssetFixture):
    def test_exact_bytes_and_closed_reader(self):
        assets = self.open_assets()
        self.assertEqual(assets.read("index.html")[0], (self.root / "dist/index.html").read_bytes())
        self.assertEqual(assets.read("assets/app.js")[0], b"'fixture';")
        for invalid in (
            "../manifest.json",
            "assets/../index.html",
            "index.html:stream",
            "INDEX.HTML",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(FileNotFoundError):
                assets.read(invalid)
        assets.close()
        assets.close()
        with self.assertRaises(self.contract.ArtifactError):
            assets.read("index.html")

    def test_changed_file_and_added_hardlink_are_refused(self):
        assets = self.open_assets()
        original = (self.root / "dist/index.html").read_bytes()
        (self.root / "dist/index.html").write_bytes(b"x" * len(original))
        with self.assertRaises(self.contract.ArtifactError):
            assets.read("index.html")
        (self.root / "dist/index.html").write_bytes(original)
        os.link(self.root / "dist/index.html", self.base / "extra-link.html")
        with self.assertRaises(self.contract.ArtifactError):
            assets.read("index.html")

    def test_mismatched_inventory_empty_directory_and_bounds(self):
        for mutation in ("extra", "empty", "size", "count", "total", "depth"):
            with self.subTest(mutation=mutation):
                if mutation == "extra":
                    extra = self.root / "dist/unlisted.txt"
                    extra.write_bytes(b"x")
                    self.addCleanup(extra.unlink, missing_ok=True)
                    with self.assertRaises(self.contract.ArtifactError):
                        self.open_assets()
                    extra.unlink()
                elif mutation == "empty":
                    extra = self.root / "dist/empty"
                    extra.mkdir()
                    with self.assertRaises(self.contract.ArtifactError):
                        self.open_assets()
                    extra.rmdir()
                else:
                    limit = {
                        "size": "MAX_ASSET_FILE_BYTES",
                        "count": "MAX_ASSET_FILES",
                        "total": "MAX_ASSET_TREE_BYTES",
                        "depth": "MAX_ASSET_DEPTH",
                    }[mutation]
                    with (
                        patch.object(self.contract, limit, 0),
                        self.assertRaises(self.contract.ArtifactError),
                    ):
                        self.open_assets()

    def test_server_inventory_keeps_legacy_and_rejects_unknown_helpers(self):
        server = self.manifest["server"]
        server["files"] = [r for r in server["files"] if r["path"] != "_web_shell_windows.py"]
        records = self.contract.manifest_server_records(self.manifest)
        server["tree_sha256"] = self.contract.record_tree_sha256(records)
        self.contract.load_manifest_bytes(self.contract.canonical_json_bytes(self.manifest))
        server["files"][0]["path"] = "_unknown.py"
        with self.assertRaises(self.contract.ArtifactError):
            self.contract.load_manifest_bytes(self.contract.canonical_json_bytes(self.manifest))

    def test_real_http_serves_verified_bytes_and_refuses_changed_asset(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        http_server = runtime("_web_shell_http")
        server = http_server.create_server_from_listener(
            artifact_root=self.root,
            listener=listener,
            core_origin="http://127.0.0.1:9",
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            self.addCleanup(conn.close)
            conn.request("GET", "/")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"asset fixture", response.read())
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            (self.root / "dist/assets/app.js").write_bytes(b"'changed';")
            conn.request("GET", "/assets/app.js")
            response = conn.getresponse()
            self.assertEqual(response.status, 503)
            self.assertNotIn(b"changed", response.read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())


@unittest.skipUnless(os.name == "nt", "native Windows file custody")
class WindowsShellAssetCustodyTests(_AssetFixture):
    def test_root_dist_and_ancestor_remain_pinned_until_close(self):
        assets = self.open_assets()
        for folder in (self.root / "dist", self.root, self.base):
            with self.subTest(folder=folder.name), self.assertRaises(OSError):
                folder.rename(folder.with_name(folder.name + "-moved"))
        assets.close()
        moved = self.root.with_name("released")
        self.root.rename(moved)
        moved.rename(self.root)

    def test_reparse_root_nested_directory_and_ancestor_are_refused(self):
        native = runtime("_web_shell_windows")
        for source, target in (
            (self.base / "root-link", self.root),
            (self.root / "dist/junction", self.root / "dist/assets"),
        ):
            with self.subTest(source=source.name):
                result = subprocess.run(
                    [os.environ["COMSPEC"], "/d", "/c", "mklink", "/J", str(source), str(target)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, "test junction creation failed")
                try:
                    with self.assertRaises((OSError, self.contract.ArtifactError)):
                        if source.name == "root-link":
                            native.Directory.open(source / "dist")
                        else:
                            self.open_assets()
                finally:
                    source.rmdir()

    def test_named_stream_is_refused_before_open_and_on_read(self):
        assets = self.open_assets()
        stream = Path(str(self.root / "dist/index.html") + ":extra")
        stream.write_bytes(b"unlisted stream")
        with self.assertRaises(self.contract.ArtifactError):
            assets.read("index.html")
        assets.close()
        with self.assertRaises(self.contract.ArtifactError):
            self.open_assets()

    def test_windows_alias_components_and_shared_writers_are_refused(self):
        native = runtime("_web_shell_windows")
        for name in ("CON", "COM1.txt", "NUL.json", "file.", "file ", "file:stream", "a/b", ".."):
            with self.subTest(name=name), self.assertRaises(OSError):
                native._component(name)
        assets = self.open_assets()
        with (
            (self.root / "dist/index.html").open("r+b"),
            self.assertRaises(self.contract.ArtifactError),
        ):
            assets.read("index.html")

    def test_failed_manifest_does_not_leak_directory_handles(self):
        (self.root / "manifest.json").write_bytes(b"{}")
        with self.assertRaises(self.contract.ArtifactError):
            self.open_assets()
        moved = self.root.with_name("after-failure")
        self.root.rename(moved)
        moved.rename(self.root)
