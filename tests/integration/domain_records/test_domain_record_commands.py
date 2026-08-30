from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.app.services.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.domain_records.commands import (
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from branespace.app.services.domain_records.queries import (
    DomainRecordQueryUnavailable,
    query_domain_records,
    read_domain_record,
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
            self.assertEqual(len(semantic.rows), 1)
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


if __name__ == "__main__":
    unittest.main()
