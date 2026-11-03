from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.commands import (
    DomainRecordCommandRejected,
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from branespace.app.services.extensions.domain_records.queries import (
    DomainRecordQueryUnavailable,
    query_domain_records,
    read_domain_record,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_snapshot,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from tests.support.plugins.lifecycle import (
    initialized_home,
    install_enable_activate_plugin,
)

PLUGIN_ID = "ai.example.catalog_item"
RECORD_TYPE_ID = "example.catalog_item.v1"


class DomainRecordCommandTests(unittest.TestCase):
    def test_semantic_snapshot_fails_closed_when_currentness_is_unavailable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.assertRaises(DomainRecordQueryUnavailable),
        ):
            read_domain_record_semantic_snapshot(
                app_home=Path(temporary) / "missing-home",
                plugin_source_roots=(),
            )

    def test_create_replace_query_replay_and_tombstone_are_one_generic_graph(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home = initialized_home(root)
            source_root = root / "sources"
            _write_plugin(source_root)
            install_enable_activate_plugin(app_home, PLUGIN_ID, source_root)

            (activated,) = list_activated_domain_record_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )
            create_action = str(uuid.uuid4())
            created = create_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=create_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=create_action,
                document={"title": "First item", "note": "Original"},
            )
            self.assertEqual(created.result_state, "created")
            self.assertEqual(created.revision, 1)
            self.assertEqual(created.lifecycle_state, "active")
            self.assertIsNotNone(created.record_id)

            replayed = create_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=create_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=create_action,
                document={"title": "First item", "note": "Original"},
            )
            self.assertEqual(replayed.result_state, "duplicate_completed")
            self.assertTrue(replayed.replayed)
            self.assertEqual(replayed.record_id, created.record_id)
            self.assertEqual(replayed.revision, 1)

            page = query_domain_records(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                limit=50,
                cursor=None,
            )
            self.assertEqual(len(page.records), 1)
            self.assertEqual(page.records[0].label, "First item")

            exact = read_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                record_id=created.record_id or "",
            )
            self.assertIsNotNone(exact)
            assert exact is not None
            self.assertEqual(
                dict(exact.document or {}), {"note": "Original", "title": "First item"}
            )

            replace_action = str(uuid.uuid4())
            replaced = replace_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=replace_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=replace_action,
                record_id=created.record_id or "",
                expected_revision=1,
                document={"title": "Revised item", "note": "Updated"},
            )
            self.assertEqual(replaced.result_state, "updated")
            self.assertEqual(replaced.revision, 2)

            stale_action = str(uuid.uuid4())
            stale = replace_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=stale_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=stale_action,
                record_id=created.record_id or "",
                expected_revision=1,
                document={"title": "Stale item", "note": "Must not win"},
            )
            self.assertEqual(stale.result_state, "revision_conflict")
            stale_replay = replace_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=stale_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=stale_action,
                record_id=created.record_id or "",
                expected_revision=1,
                document={"title": "Stale item", "note": "Must not win"},
            )
            self.assertEqual(stale_replay.result_state, "revision_conflict")
            self.assertTrue(stale_replay.replayed)

            semantic = read_domain_record_semantic_snapshot(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )
            revised_exact = read_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                record_id=created.record_id or "",
            )
            self.assertIsNotNone(revised_exact)
            assert revised_exact is not None
            self.assertEqual(len(semantic.rows), 1)
            self.assertEqual(
                revised_exact.version_brane_id,
                semantic.rows[0].current_version_brane_id,
            )
            self.assertEqual(revised_exact.record.revision, semantic.rows[0].revision)
            self.assertEqual(semantic.rows[0].semantic_text, "Revised item\nUpdated")
            self.assertTrue(semantic.rows[0].changed_at.endswith("Z"))
            with closing(connect_existing_database(database_path(app_home))) as connection:
                content_relation_id = connection.execute(
                    """
                    SELECT r.id
                    FROM relations AS r
                    JOIN relation_participants AS rp ON rp.relation_id = r.id
                    WHERE r.relation_type = ?
                      AND rp.target_type = 'brane'
                      AND rp.target_id = ?
                    """,
                    (
                        "example.catalog_item.content",
                        semantic.rows[0].current_version_brane_id,
                    ),
                ).fetchone()["id"]
                connection.execute(
                    "UPDATE relations SET relation_type = ? WHERE id = ?",
                    ("example.catalog_item.has_version", content_relation_id),
                )
            with self.assertRaises(DomainRecordQueryUnavailable):
                query_domain_records(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id=RECORD_TYPE_ID,
                    declaration_digest=activated.declaration_digest,
                    limit=50,
                    cursor=None,
                )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute(
                    "UPDATE relations SET relation_type = ? WHERE id = ?",
                    ("example.catalog_item.content", content_relation_id),
                )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                # Explicit operator corruption bypasses the native FK for this
                # independent readback check; ordinary DML cannot create it.
                connection.execute("PRAGMA foreign_keys = OFF")
                connection.execute(
                    """
                    UPDATE plugin_domain_record_current
                    SET content_object_id = ?
                    WHERE declaring_plugin_id = ?
                      AND record_type_id = ?
                      AND record_id = ?
                    """,
                    ("b" * 64, PLUGIN_ID, RECORD_TYPE_ID, created.record_id),
                )
            with self.assertRaises(DomainRecordQueryUnavailable):
                read_domain_record_semantic_snapshot(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE plugin_domain_record_current
                    SET content_object_id = ?
                    WHERE declaring_plugin_id = ?
                      AND record_type_id = ?
                      AND record_id = ?
                    """,
                    (
                        semantic.rows[0].content_object_id,
                        PLUGIN_ID,
                        RECORD_TYPE_ID,
                        created.record_id,
                    ),
                )

            tombstone_action = str(uuid.uuid4())
            tombstoned = tombstone_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=tombstone_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=tombstone_action,
                record_id=created.record_id or "",
                expected_revision=2,
            )
            self.assertEqual(tombstoned.result_state, "tombstoned")
            self.assertEqual(tombstoned.revision, 2)

            empty_page = query_domain_records(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                limit=50,
                cursor=None,
            )
            self.assertEqual(empty_page.records, ())
            tombstoned_read = read_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                record_id=created.record_id or "",
            )
            self.assertIsNotNone(tombstoned_read)
            assert tombstoned_read is not None
            self.assertEqual(tombstoned_read.record.lifecycle_state, "tombstoned")
            self.assertIsNone(tombstoned_read.document)

            original_create_replay = create_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=create_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=create_action,
                document={"title": "First item", "note": "Original"},
            )
            self.assertEqual(original_create_replay.result_state, "duplicate_completed")
            self.assertEqual(original_create_replay.revision, 1)
            self.assertEqual(original_create_replay.lifecycle_state, "active")

            with closing(connect_readonly_database(database_path(app_home))) as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) AS count FROM branes WHERE brane_type IN (?, ?)",
                        ("example.catalog_item", "example.catalog_item.version"),
                    ).fetchone()["count"],
                    3,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) AS count FROM relations WHERE relation_type IN (?, ?)",
                        ("example.catalog_item.has_version", "example.catalog_item.content"),
                    ).fetchone()["count"],
                    4,
                )

    def test_record_reference_is_atomic_typed_and_historically_stable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home = initialized_home(root)
            source_root = root / "sources"
            _write_relational_plugin(source_root)
            install_enable_activate_plugin(app_home, PLUGIN_ID, source_root)
            activated = {
                item.declaration.record_type_id: item
                for item in list_activated_domain_record_types(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            }
            account = activated["example.account.v1"]
            contact = activated["example.contact.v1"]
            account_action = str(uuid.uuid4())
            account_result = create_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=account_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id="example.account.v1",
                declaration_digest=account.declaration_digest,
                action_id=account_action,
                document={"name": "Analytical Engines Ltd"},
            )
            account_id = account_result.record_id or ""

            invalid_action = str(uuid.uuid4())
            with self.assertRaisesRegex(DomainRecordCommandRejected, "active record"):
                create_domain_record(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    authority_scope="local-test-authority",
                    idempotency_key=invalid_action,
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id="example.contact.v1",
                    declaration_digest=contact.declaration_digest,
                    action_id=invalid_action,
                    document={
                        "name": "Ada Lovelace",
                        "account_id": str(uuid.uuid4()),
                    },
                )
            self.assertEqual(
                query_domain_records(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id="example.contact.v1",
                    declaration_digest=contact.declaration_digest,
                    limit=50,
                    cursor=None,
                ).records,
                (),
            )

            contact_action = str(uuid.uuid4())
            contact_result = create_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=contact_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id="example.contact.v1",
                declaration_digest=contact.declaration_digest,
                action_id=contact_action,
                document={"name": "Ada Lovelace", "account_id": account_id},
            )
            contact_id = contact_result.record_id or ""
            with closing(connect_readonly_database(database_path(app_home))) as connection:
                relation = connection.execute(
                    """
                    SELECT r.id
                    FROM relations AS r
                    JOIN relation_participants AS source
                      ON source.relation_id = r.id
                     AND source.role = 'version'
                    JOIN relation_participants AS target
                      ON target.relation_id = r.id
                     AND target.role = 'target_record'
                    WHERE r.relation_type = ?
                      AND target.target_id = ?
                    """,
                    ("example.contact.belongs_to_account", account_id),
                ).fetchone()
                self.assertIsNotNone(relation)

            tombstone_action = str(uuid.uuid4())
            tombstone_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=tombstone_action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id="example.account.v1",
                declaration_digest=account.declaration_digest,
                action_id=tombstone_action,
                record_id=account_id,
                expected_revision=1,
            )
            historical = read_domain_record(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=PLUGIN_ID,
                record_type_id="example.contact.v1",
                declaration_digest=contact.declaration_digest,
                record_id=contact_id,
            )
            self.assertEqual(
                dict(historical.document or {}),
                {
                    "account_id": account_id,
                    "name": "Ada Lovelace",
                },
            )
            with self.assertRaisesRegex(DomainRecordCommandRejected, "active record"):
                action = str(uuid.uuid4())
                create_domain_record(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    authority_scope="local-test-authority",
                    idempotency_key=action,
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id="example.contact.v1",
                    declaration_digest=contact.declaration_digest,
                    action_id=action,
                    document={"name": "Charles Babbage", "account_id": account_id},
                )

            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute(
                    "UPDATE relations SET relation_type = ? WHERE id = ?",
                    ("example.contact.has_version", relation["id"]),
                )
            with self.assertRaises(DomainRecordQueryUnavailable):
                read_domain_record(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id="example.contact.v1",
                    declaration_digest=contact.declaration_digest,
                    record_id=contact_id,
                )

    def test_historical_array_references_keep_exact_versions_and_duplicate_positions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home = initialized_home(root)
            source_root = root / "sources"
            _write_relational_plugin(source_root)
            path = source_root / "catalog_item" / "plugin.json"
            manifest = json.loads(path.read_text())
            contact = manifest["domain_record_types"][1]
            contact["record_schema"]["properties"].pop("account_id")
            contact["record_schema"]["properties"]["captures"] = {
                "type": "array",
                "maxItems": 5,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "record_id": {"type": "string", "minLength": 36, "maxLength": 36},
                        "revision": {"type": "integer", "minimum": 1},
                    },
                    "required": ["record_id", "revision"],
                },
            }
            contact["record_schema"]["required"] = ["name", "captures"]
            contact["record_references"] = [
                {
                    "record_id_path": ["captures", None, "record_id"],
                    "revision_path": ["captures", None, "revision"],
                    "target_record_type_id": "example.account.v1",
                    "relation_type": "example.contact.belongs_to_account",
                }
            ]
            path.write_text(json.dumps(manifest))
            install_enable_activate_plugin(app_home, PLUGIN_ID, source_root)
            catalog = {
                item.declaration.record_type_id: item
                for item in list_activated_domain_record_types(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            }

            def identity(kind):
                return dict(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    declaring_plugin_id=PLUGIN_ID,
                    record_type_id=kind,
                    declaration_digest=catalog[kind].declaration_digest,
                )

            def mutate(operation, kind, **values):
                action = str(uuid.uuid4())
                return operation(
                    **identity(kind),
                    authority_scope="local-test-authority",
                    action_id=action,
                    idempotency_key=action,
                    **values,
                )

            target = mutate(
                create_domain_record, "example.account.v1", document={"name": "Original"}
            )
            mutate(
                replace_domain_record,
                "example.account.v1",
                record_id=target.record_id,
                expected_revision=1,
                document={"name": "Changed"},
            )
            mutate(
                tombstone_domain_record,
                "example.account.v1",
                record_id=target.record_id,
                expected_revision=2,
            )
            captures = [
                {"record_id": target.record_id, "revision": revision} for revision in (1, 2, 1)
            ]
            result = mutate(
                create_domain_record,
                "example.contact.v1",
                document={"name": "Report", "captures": captures},
            )
            saved = read_domain_record(**identity("example.contact.v1"), record_id=result.record_id)
            self.assertEqual([dict(row) for row in saved.document["captures"]], captures)
            with closing(connect_readonly_database(database_path(app_home))) as connection:
                roles = connection.execute(
                    "SELECT p.role FROM relation_participants p JOIN relations r ON r.id=p.relation_id "
                    "WHERE r.relation_type='example.contact.belongs_to_account' AND p.position=1 ORDER BY p.role"
                ).fetchall()
                self.assertEqual(
                    [row[0] for row in roles], ["version[0]", "version[1]", "version[2]"]
                )
                before = connection.execute("SELECT count(*) FROM events").fetchone()[0]
            for invalid in (3, 999):
                with self.subTest(revision=invalid), self.assertRaises(DomainRecordCommandRejected):
                    mutate(
                        create_domain_record,
                        "example.contact.v1",
                        document={
                            "name": "Invalid",
                            "captures": [{"record_id": target.record_id, "revision": invalid}],
                        },
                    )
            with closing(connect_readonly_database(database_path(app_home))) as connection:
                self.assertEqual(
                    connection.execute("SELECT count(*) FROM events").fetchone()[0], before
                )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute(
                    "DELETE FROM relations WHERE id IN (SELECT relation_id FROM relation_participants "
                    "WHERE role='version[2]')"
                )
            with self.assertRaises(DomainRecordQueryUnavailable):
                read_domain_record(**identity("example.contact.v1"), record_id=result.record_id)


def _write_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "catalog_item"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": PLUGIN_ID,
        "name": "Catalog Item",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": ["example.catalog_item", "example.catalog_item.version"],
        "relation_types": [
            "example.catalog_item.has_version",
            "example.catalog_item.content",
        ],
        "event_types": [
            "example.catalog_item.created",
            "example.catalog_item.replaced",
            "example.catalog_item.tombstoned",
        ],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "domain_record_types": [
            {
                "record_type_id": RECORD_TYPE_ID,
                "stable_brane_type": "example.catalog_item",
                "version_brane_type": "example.catalog_item.version",
                "has_version_relation_type": "example.catalog_item.has_version",
                "version_content_relation_type": "example.catalog_item.content",
                "created_event_type": "example.catalog_item.created",
                "replaced_event_type": "example.catalog_item.replaced",
                "tombstoned_event_type": "example.catalog_item.tombstoned",
                "record_schema_id": "example.catalog_item.schema.v1",
                "record_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "title": {"type": "string", "minLength": 1, "maxLength": 100},
                        "note": {"type": "string", "maxLength": 500},
                    },
                    "required": ["title", "note"],
                },
                "display": {"label_field": "/title", "summary_fields": ["/note"]},
                "semantic_fields": ["/title", "/note"],
            }
        ],
        "domain_record_presentations": [
            {
                "id": "example.catalog_item.create.v1",
                "domain_record_type_id": RECORD_TYPE_ID,
                "operation": "create",
                "title": "Create item",
                "description": "Create one item.",
                "fields": [
                    {"name": "title", "label": "Title", "control": "text"},
                    {"name": "note", "label": "Note", "control": "multiline_text"},
                ],
                "action_label": "Create",
            },
            {
                "id": "example.catalog_item.read.v1",
                "domain_record_type_id": RECORD_TYPE_ID,
                "operation": "read",
                "title": "Item",
                "description": "Read one item.",
                "fields": [
                    {"name": "title", "label": "Title", "control": "text"},
                    {"name": "note", "label": "Note", "control": "multiline_text"},
                ],
            },
            {
                "id": "example.catalog_item.update.v1",
                "domain_record_type_id": RECORD_TYPE_ID,
                "operation": "update",
                "title": "Update item",
                "description": "Replace one item.",
                "fields": [
                    {"name": "title", "label": "Title", "control": "text"},
                    {"name": "note", "label": "Note", "control": "multiline_text"},
                ],
                "action_label": "Save",
            },
            {
                "id": "example.catalog_item.delete.v1",
                "domain_record_type_id": RECORD_TYPE_ID,
                "operation": "delete",
                "title": "Remove item",
                "description": "Remove one item from active use.",
                "action_label": "Remove",
                "confirmation": "Remove this item?",
            },
        ],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_relational_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "catalog_item"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": PLUGIN_ID,
        "name": "Relational Catalog",
        "version": "0.2.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [
            "example.account",
            "example.account.version",
            "example.contact",
            "example.contact.version",
        ],
        "relation_types": [
            "example.account.has_version",
            "example.account.content",
            "example.contact.has_version",
            "example.contact.content",
            "example.contact.belongs_to_account",
        ],
        "event_types": [
            "example.account.created",
            "example.account.replaced",
            "example.account.tombstoned",
            "example.contact.created",
            "example.contact.replaced",
            "example.contact.tombstoned",
        ],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "domain_record_types": [
            {
                "record_type_id": "example.account.v1",
                "stable_brane_type": "example.account",
                "version_brane_type": "example.account.version",
                "has_version_relation_type": "example.account.has_version",
                "version_content_relation_type": "example.account.content",
                "created_event_type": "example.account.created",
                "replaced_event_type": "example.account.replaced",
                "tombstoned_event_type": "example.account.tombstoned",
                "record_schema_id": "example.account.schema.v1",
                "record_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 160}},
                    "required": ["name"],
                },
                "display": {"label_field": "/name", "summary_fields": []},
                "semantic_fields": ["/name"],
            },
            {
                "record_type_id": "example.contact.v1",
                "stable_brane_type": "example.contact",
                "version_brane_type": "example.contact.version",
                "has_version_relation_type": "example.contact.has_version",
                "version_content_relation_type": "example.contact.content",
                "created_event_type": "example.contact.created",
                "replaced_event_type": "example.contact.replaced",
                "tombstoned_event_type": "example.contact.tombstoned",
                "record_schema_id": "example.contact.schema.v1",
                "record_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 160},
                        "account_id": {
                            "type": "string",
                            "minLength": 36,
                            "maxLength": 36,
                        },
                    },
                    "required": ["name", "account_id"],
                },
                "display": {"label_field": "/name", "summary_fields": []},
                "semantic_fields": ["/name"],
                "record_references": [
                    {
                        "field": "account_id",
                        "target_record_type_id": "example.account.v1",
                        "relation_type": "example.contact.belongs_to_account",
                    }
                ],
            },
        ],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
