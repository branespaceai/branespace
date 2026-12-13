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


class NativeRecordSnapshotTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.services.extensions.domain_records.catalog import (
            list_activated_domain_record_types,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.catalog import schema_plan
        from tests.integration.domain_records import test_domain_record_commands as fixture
        from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = initialized_home(self.root)
        self.sources = self.root / "catalog"
        fixture._write_plugin(self.sources)
        install_enable_activate_plugin(self.home, fixture.PLUGIN_ID, self.sources)
        (self.activated,) = list_activated_domain_record_types(
            app_home=self.home, plugin_source_roots=(self.sources,)
        )
        self.request = self.activated.schema_request
        self.plan = schema_plan(self.request)
        self.snapshot = self.root / "snapshot"

    def test_database_only_restore_preserves_historical_native_versions_after_disable(self):
        from uuid import uuid4

        from branespace.app.services.extensions.domain_records.authority import (
            core_local_record_storage,
        )
        from branespace.app.services.extensions.domain_records.commands import (
            create_domain_record,
            replace_domain_record,
        )
        from branespace.app.services.extensions.domain_records.queries import read_domain_record
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )
        from branespace.kernel.domain.domain_records.storage import RecordVersionKey

        common = dict(
            app_home=self.home,
            plugin_source_roots=(self.sources,),
            declaring_plugin_id=self.request.plugin_id,
            record_type_id=self.request.declarations[0].record_type_id,
            declaration_digest=self.activated.declaration_digest,
        )
        versions = []
        documents = (
            {"title": "First", "note": "Original"},
            {"title": "Second", "note": "Replacement"},
        )
        for index, document in enumerate(documents):
            action = str(uuid4())
            arguments = dict(
                common,
                authority_scope="snapshot-fixture",
                idempotency_key=action,
                action_id=action,
                document=document,
            )
            if index == 0:
                result = create_domain_record(**arguments)
            else:
                result = replace_domain_record(
                    **arguments, record_id=result.record_id, expected_revision=1
                )
            exact = read_domain_record(**common, record_id=result.record_id)
            with (
                core_local_record_storage(self.home) as storage,
                storage.snapshot() as session,
            ):
                retained = session.domain_records.get(
                    declaring_plugin_id=self.request.plugin_id,
                    record_type_id=common["record_type_id"],
                    record_id=result.record_id,
                )
                self.assertEqual(retained.current_version_brane_id, exact.version_brane_id)
                versions.append(
                    RecordVersionKey(
                        retained.record_id,
                        retained.revision,
                        retained.current_version_brane_id,
                        retained.content_object_id,
                    )
                )
        disable_plugin(home=self.home, plugin_id=self.request.plugin_id, command_origin="local.cli")
        create_node_snapshot(app_home=self.home, destination=self.snapshot, node_is_stopped=True)
        inspected = verify_node_snapshot(self.snapshot)
        self.assertEqual([row.path for row in inspected.databases], ["data/branespace.sqlite3"])
        restored = self.root / "restored"
        restore_node_snapshot(snapshot_path=self.snapshot, app_home=restored)
        with (
            core_local_record_storage(restored) as storage,
            storage.snapshot() as session,
            patch.object(
                SQLiteStructuredContentStore,
                "read",
                side_effect=AssertionError("Document fallback"),
            ),
        ):
            session.record_fields.require_prepared(self.request)
            for version, document in zip(versions, documents, strict=True):
                self.assertEqual(
                    dict(
                        session.record_fields.read(
                            request=self.request,
                            record_type_id=common["record_type_id"],
                            version=version,
                        )
                    ),
                    document,
                )
        self.assertFalse((restored / "data" / "plugins").exists())

    def test_incomplete_preparation_survives_without_claiming_completion(self):
        from dataclasses import replace

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.sqlite.database.manager import connect_readonly_database
        from branespace.data_layer.sqlite.extensions.domain_records.catalog import (
            SchemaCatalog,
            schema_plan,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.preparation import SchemaJournal
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        changed_release = replace(self.request, plugin_version="0.2.0")
        with (
            select_core_storage(self.home) as selected,
            personal_storage_maintenance(self.home),
            patch.object(SchemaJournal, "settle", side_effect=RuntimeError("fixture-interrupted")),
            self.assertRaisesRegex(RuntimeError, "fixture-interrupted"),
        ):
            selected.record_schema_maintenance().prepare(changed_release)
        with (
            select_core_storage(self.home) as selected,
            self.assertRaises(ConversationStorageError),
            selected.conversation_storage().session(readonly=True),
        ):
            self.fail("Incomplete preparation admitted an ordinary session before snapshot.")
        create_node_snapshot(app_home=self.home, destination=self.snapshot, node_is_stopped=True)
        verify_node_snapshot(self.snapshot)
        restored = self.root / "restored"
        restore_node_snapshot(snapshot_path=self.snapshot, app_home=restored)
        with (
            select_core_storage(restored) as restored_selected,
            self.assertRaises(ConversationStorageError),
            restored_selected.conversation_storage().session(readonly=True),
        ):
            self.fail("Incomplete preparation admitted an ordinary session after restore.")
        with closing(connect_readonly_database(database_path(restored))) as connection:
            connection.execute("BEGIN")
            catalog = SchemaCatalog(connection)
            catalog.require_prepared(self.request)
            with self.assertRaises(RecordSchemaUnavailable):
                catalog.require_prepared(changed_release)
            pending = connection.execute(
                "SELECT request_digest FROM plugin_record_schema_preparations "
                "WHERE completion_event_id IS NULL"
            )
            self.assertEqual([row[0] for row in pending], [schema_plan(changed_release).digest])
        with (
            select_core_storage(restored) as restored_selected,
            personal_storage_maintenance(restored),
        ):
            restored_selected.record_schema_maintenance().prepare(changed_release)
        with (
            select_core_storage(restored) as restored_selected,
            restored_selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            session.record_fields.require_prepared(self.request)
            session.record_fields.require_prepared(changed_release)
            self.assertEqual(
                session._connection.execute(
                    "SELECT count(*) FROM plugin_record_schema_preparations "
                    "WHERE completion_event_id IS NULL"
                ).fetchone()[0],
                0,
            )

    def test_changed_native_catalog_is_rejected_even_with_updated_archive_hashes(self):
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        create_node_snapshot(app_home=self.home, destination=self.snapshot, node_is_stopped=True)
        for mode in ("missing_guard", "extra_dependent", "altered_roster", "missing_projection"):
            with self.subTest(mode=mode):
                candidate = self.root / mode
                shutil.copytree(self.snapshot, candidate)
                path = database_path(candidate / "home")
                path.chmod(0o600)
                with closing(connect_database(path)) as connection:
                    if mode == "missing_guard":
                        trigger = next(
                            item for item in self.plan.objects[0] if item.kind == "trigger"
                        )
                        connection.execute("DROP TRIGGER " + identifier(trigger.name))
                    elif mode == "extra_dependent":
                        connection.execute(
                            "CREATE INDEX rogue_record_index ON "
                            + identifier(self.plan.layouts[0].root.name)
                            + "(revision)"
                        )
                    elif mode == "altered_roster":
                        connection.execute(
                            "UPDATE plugin_record_field_objects SET definition_digest=? WHERE ordinal=0",
                            ("sha256:" + "f" * 64,),
                        )
                    else:
                        connection.execute("DELETE FROM plugin_record_preparation_layouts")
                        connection.execute("DELETE FROM plugin_record_schema_preparations")
                        connection.execute("DELETE FROM plugin_record_field_objects")
                        connection.execute("DELETE FROM plugin_record_field_layouts")
                manifest_path = candidate / "manifest.json"
                manifest = json.loads(manifest_path.read_bytes())
                raw = path.read_bytes()
                next(
                    item for item in manifest["files"] if item["path"] == "data/branespace.sqlite3"
                ).update(sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw))
                PersonalSnapshotInventoryTests._write_canonical_manifest(
                    self, manifest_path, manifest
                )
                with self.assertRaises(NodeSnapshotError):
                    verify_node_snapshot(candidate)
                target = self.root / (mode + "-restored")
                with self.assertRaises(NodeSnapshotError):
                    restore_node_snapshot(snapshot_path=candidate, app_home=target)
                self.assertFalse(target.exists())

    def test_source_snapshot_refuses_a_missing_native_guard(self):
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        trigger = next(item for item in self.plan.objects[0] if item.kind == "trigger")
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute("DROP TRIGGER " + identifier(trigger.name))
        with self.assertRaises(NodeSnapshotError):
            create_node_snapshot(
                app_home=self.home, destination=self.snapshot, node_is_stopped=True
            )
        self.assertFalse(self.snapshot.exists())
