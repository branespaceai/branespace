from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types as list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.commands import (
    create_domain_record as create_domain_record,
)
from branespace.app.services.extensions.domain_records.queries import (
    DomainRecordQueryUnavailable,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_snapshot,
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
