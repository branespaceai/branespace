"""One selected personal database, with inert file bytes and no split-store import."""

import hashlib
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.backups.admission import snapshot_storage_revision
from branespace.app.services.backups.commands import create_node_snapshot, restore_node_snapshot
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.app.services.backups.queries import verify_node_snapshot
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.database.snapshot_inspection import (
    NodeSnapshotDatabaseError,
    hold_stopped_node_databases,
    inspect_snapshot_databases,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.substrate.snapshots import canonical_json_bytes

_PLUGIN_ID = "ai.branespace.fixture.snapshot_memory"
_PLUGIN_MANIFEST_DIGEST = "sha256:" + "a" * 64


class PersonalSnapshotInventoryTests(unittest.TestCase):
    def test_create_refuses_an_additional_database_without_modifying_the_source(self) -> None:
        for relative_path in (
            f"data/plugins/{_PLUGIN_ID}/plugin.sqlite3",
            f"data/plugins/{_PLUGIN_ID}/renamed.bin",
            "data/other.sqlite3",
        ):
            with self.subTest(path=relative_path), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                home = self._initialize_home(root / "home")
                second = home / relative_path
                second.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(database_path(home), second)
                second.chmod(0o600)
                before = second.read_bytes()
                destination = root / "snapshot"
                with self.assertRaisesRegex(
                    NodeSnapshotError, "additional SQLite database|plugin-private data"
                ):
                    create_node_snapshot(
                        app_home=home, destination=destination, node_is_stopped=True
                    )
                self.assertFalse(destination.exists())
                self.assertEqual(second.read_bytes(), before)

    def test_legacy_private_database_history_is_rejected_in_source_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(app_home=home, destination=snapshot, node_is_stopped=True)
            for target in (home, snapshot / "home"):
                self._record_legacy_private_database_history(target)
            with self.assertRaisesRegex(NodeSnapshotError, "every process is stopped") as rejected:
                create_node_snapshot(
                    app_home=home, destination=root / "rejected", node_is_stopped=True
                )
            self.assertIn("legacy split-store history", str(rejected.exception.__cause__))
            manifest_path = snapshot / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            raw = database_path(snapshot / "home").read_bytes()
            next(
                row for row in manifest["files"] if row["path"] == "data/branespace.sqlite3"
            ).update(sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw))
            self._write_canonical_manifest(manifest_path, manifest)
            with self.assertRaisesRegex(NodeSnapshotError, "invalid SQLite database"):
                verify_node_snapshot(snapshot)
            restored = root / "restored"
            with self.assertRaises(NodeSnapshotError):
                restore_node_snapshot(snapshot_path=snapshot, app_home=restored)
            self.assertFalse(restored.exists())

    def test_native_inspection_rejects_invalid_inventory_before_opening_databases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = self._initialize_home(Path(tmpdir).resolve() / "home")
            revision = snapshot_storage_revision(home)
            core = "data/branespace.sqlite3"
            plugin = f"data/plugins/{_PLUGIN_ID}/plugin.sqlite3"
            for paths in ((), (core, core), (core, plugin), (plugin,)):
                with (
                    self.subTest(paths=paths),
                    patch(
                        "branespace.data_layer.sqlite.database.snapshot_inspection.sqlite3.connect",
                        side_effect=AssertionError("invalid inventory must not open a database"),
                    ),
                ):
                    with (
                        self.assertRaisesRegex(NodeSnapshotDatabaseError, "single selected"),
                        hold_stopped_node_databases(
                            app_home=home,
                            core_revision=revision,
                            durable_relative_paths=paths,
                            coordination_database_paths=(),
                        ),
                    ):
                        self.fail("invalid inventory was admitted")
                    with self.assertRaisesRegex(NodeSnapshotDatabaseError, "single selected"):
                        inspect_snapshot_databases(
                            payload_root=home, core_revision=revision, durable_relative_paths=paths
                        )

    def test_verify_and_restore_reject_split_store_manifest_and_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(app_home=home, destination=snapshot, node_is_stopped=True)
            for mode in (
                "entry",
                "duplicate",
                "missing",
                "plugin_identity",
                "unlisted_payload",
                "renamed_payload",
            ):
                with self.subTest(mode=mode):
                    candidate = root / mode
                    shutil.copytree(snapshot, candidate)
                    manifest_path = candidate / "manifest.json"
                    manifest = json.loads(manifest_path.read_bytes())
                    if mode == "missing":
                        manifest["databases"] = []
                    elif mode == "duplicate":
                        manifest["databases"] *= 2
                    elif mode == "plugin_identity":
                        manifest["databases"][0]["plugin_id"] = _PLUGIN_ID
                    else:
                        directory = f"data/plugins/{_PLUGIN_ID}"
                        path = directory + (
                            "/renamed.bin" if mode == "renamed_payload" else "/plugin.sqlite3"
                        )
                        payload_file = candidate / "home" / path
                        payload_file.parent.mkdir(mode=0o700, parents=True)
                        shutil.copyfile(database_path(home), payload_file)
                        payload_file.chmod(0o600)
                        raw = payload_file.read_bytes()
                        manifest["files"].append(
                            {
                                "path": path,
                                "mode": "0600",
                                "size_bytes": len(raw),
                                "sha256": hashlib.sha256(raw).hexdigest(),
                            }
                        )
                        manifest["directories"].extend(
                            [{"path": name, "mode": "0700"} for name in ("data/plugins", directory)]
                        )
                        if mode == "entry":
                            manifest["databases"].append(
                                {
                                    "path": path,
                                    "kind": "plugin",
                                    "plugin_id": _PLUGIN_ID,
                                    "migration_ledger": [
                                        {
                                            "applied_at": "2026-10-17T00:00:00Z",
                                            "checksum": "a" * 64,
                                            "manifest_digest": _PLUGIN_MANIFEST_DIGEST,
                                            "migration_path": "migrations/0001.sql",
                                            "name": "0001.sql",
                                            "plugin_id": _PLUGIN_ID,
                                            "plugin_version": "1.0.0",
                                            "sequence": 1,
                                        }
                                    ],
                                }
                            )
                    for field in ("files", "directories"):
                        manifest[field].sort(key=lambda row: row["path"])
                    self._write_canonical_manifest(manifest_path, manifest)
                    with self.assertRaises(NodeSnapshotError):
                        verify_node_snapshot(candidate)
                    target = root / (mode + "-restored")
                    with self.assertRaises(NodeSnapshotError):
                        restore_node_snapshot(snapshot_path=candidate, app_home=target)
                    self.assertFalse(target.exists())

    def _record_legacy_private_database_history(self, home: Path) -> None:
        with closing(connect_database(database_path(home))) as connection:
            SQLiteEventStore(connection).append(
                event_type="kernel.plugin.migration.succeeded",
                actor_id=None,
                source="kernel.plugins",
                payload={
                    "plugin_id": _PLUGIN_ID,
                    "name": "Snapshot Memory",
                    "version": "1.0.0",
                    "manifest_path": "/external/plugin.json",
                    "manifest_digest": _PLUGIN_MANIFEST_DIGEST,
                    "applied_count": 1,
                },
            )

    def test_uploaded_database_bytes_remain_a_physical_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            raw = database_path(home).read_bytes()
            stored = LocalObjectStore(root=home / "objects").put(raw)
            snapshot = root / "snapshot"
            create_node_snapshot(app_home=home, destination=snapshot, node_is_stopped=True)
            inspection = verify_node_snapshot(snapshot)
            self.assertEqual(
                [entry.path for entry in inspection.databases], ["data/branespace.sqlite3"]
            )
            restored = root / "restored"
            restore_node_snapshot(snapshot_path=snapshot, app_home=restored)
            object_path = (
                restored / "objects/sha256" / stored.object_id.value[:2] / stored.object_id.value
            )
            self.assertEqual(object_path.read_bytes(), raw)

    def _initialize_home(self, home: Path) -> Path:
        initialize_selected_core(home)
        return home

    def _write_canonical_manifest(self, path: Path, manifest: object) -> None:
        path.chmod(0o600)
        path.write_bytes(canonical_json_bytes(manifest) + b"\n")
        path.chmod(0o400)
