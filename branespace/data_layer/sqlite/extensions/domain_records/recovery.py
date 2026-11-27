"""Read-only recovery proof for retained native schemas, independent of plugins.

Canonical preparation events bind the finite native roster. Unsettled intent is
preserved as unsettled; inspection never creates, repairs or adopts schema.
"""

import hashlib

from branespace.data_layer.common.domain_record_fields.preparation import digest
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

from .catalog import EVENT_SOURCE, LAYOUT_BRANE_TYPE, PREPARATION_BRANE_TYPE, SchemaCatalog


class RetainedRecordCatalog(SchemaCatalog):
    def inspect(self):
        self.require_transaction()
        self._event_ids = set()
        layouts = {}
        for row in self._connection.execute(
            "SELECT * FROM plugin_record_field_layouts ORDER BY layout_digest"
        ).fetchall():
            facts = self._layout(row)
            layouts[row["layout_digest"]] = (row, facts)
        referenced = set()
        for row in self._connection.execute(
            "SELECT * FROM plugin_record_schema_preparations ORDER BY request_digest"
        ).fetchall():
            referenced.update(self._preparation(row, layouts))
        if referenced != set(layouts):
            raise RecordSchemaUnavailable("Retained native layout has no preparation intent.")
        canonical = {
            row[0]
            for row in self._connection.execute(
                "SELECT id FROM events WHERE source=?", (EVENT_SOURCE,)
            ).fetchall()
        }
        if canonical != self._event_ids:
            raise RecordSchemaUnavailable("Retained native preparation history is incomplete.")

    def _events(self, row, *, phase, brane_key, brane_type, facts):
        brane_id = row[brane_key]
        self._verify_brane(brane_id, brane_type)
        entered = self.verify_event(
            row["intent_event_id"], phase=phase + "_entered", brane_id=brane_id, facts=facts
        )
        self._event_ids.add(entered.id)
        if row["completion_event_id"] is not None:
            settled = self.verify_event(
                row["completion_event_id"], phase=phase + "_settled", brane_id=brane_id, facts=facts
            )
            if settled.sequence <= entered.sequence:
                raise RecordSchemaUnavailable("Retained native preparation order differs.")
            self._event_ids.add(settled.id)

    def _layout(self, row):
        objects = self._connection.execute(
            "SELECT ordinal,object_name,object_kind,definition_digest FROM plugin_record_field_objects "
            "WHERE layout_digest=? ORDER BY ordinal",
            (row["layout_digest"],),
        ).fetchall()
        if not objects or tuple(item[0] for item in objects) != tuple(range(len(objects))):
            raise RecordSchemaUnavailable("Retained native object roster is incomplete.")
        facts = {
            "plugin_id": row["declaring_plugin_id"],
            "record_type_id": row["record_type_id"],
            "declaration_digest": row["declaration_digest"],
            "compiler_id": row["compiler_id"],
            "layout_digest": row["layout_digest"],
            "root_table": row["root_table"],
            "objects": [
                {"name": item[1], "kind": item[2], "definition_digest": item[3]} for item in objects
            ],
        }
        if row["layout_digest"] != digest(
            {"compiler": row["compiler_id"], "declaration_digest": row["declaration_digest"]}
        ):
            raise RecordSchemaUnavailable("Retained native layout identity differs.")
        self._events(
            row,
            phase="layout",
            brane_key="layout_brane_id",
            brane_type=LAYOUT_BRANE_TYPE,
            facts=facts,
        )
        self._native_objects(
            facts["objects"], row["root_table"], row["completion_event_id"] is None
        )
        return facts

    def _native_objects(self, objects, root_table, pending):
        expected = {item["name"]: (item["kind"], item["definition_digest"]) for item in objects}
        tables = tuple(name for name, item in expected.items() if item[0] == "table")
        if len(expected) != len(objects) or root_table not in tables:
            raise RecordSchemaUnavailable("Retained native table roster is invalid.")
        # Bind names only as values; no saved definition is executed or admitted
        # by a table-name prefix. Automatic SQLite indexes have no separate SQL.
        actual = {}
        for row in self._connection.execute(
            "SELECT name,type,sql FROM sqlite_schema WHERE name IN ("
            + ",".join("?" for _ in expected)
            + ")",
            tuple(expected),
        ).fetchall():
            if type(row[2]) is not str:
                raise RecordSchemaUnavailable("Retained native definition is unavailable.")
            actual[row[0]] = (row[1], "sha256:" + hashlib.sha256(row[2].encode()).hexdigest())
        if any(actual[name] != expected[name] for name in actual) or (
            not pending and actual != expected
        ):
            raise RecordSchemaUnavailable("Retained native definitions differ from their receipt.")
        related = self._connection.execute(
            "SELECT name FROM sqlite_schema WHERE sql IS NOT NULL AND tbl_name IN ("
            + ",".join("?" for _ in tables)
            + ")",
            tables,
        ).fetchall()
        if any(row[0] not in expected for row in related):
            raise RecordSchemaUnavailable("Retained native schema has an unexplained dependent.")

    def _preparation(self, row, layouts):
        links = self._connection.execute(
            "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
            "WHERE request_digest=? ORDER BY ordinal",
            (row["request_digest"],),
        ).fetchall()
        if (
            not links
            or tuple(item[1] for item in links) != tuple(range(len(links)))
            or any(item[0] not in layouts for item in links)
        ):
            raise RecordSchemaUnavailable("Retained preparation layout roster differs.")
        retained = tuple(layouts[item[0]] for item in links)
        first = retained[0][0]
        if any(
            item[0]["declaring_plugin_id"] != row["declaring_plugin_id"]
            or item[0]["compiler_id"] != first["compiler_id"]
            for item in retained
        ) or (
            row["completion_event_id"] is not None
            and any(item[0]["completion_event_id"] is None for item in retained)
        ):
            raise RecordSchemaUnavailable("Retained preparation scope or completion differs.")
        facts = {
            "plugin_id": row["declaring_plugin_id"],
            "plugin_version": row["plugin_version"],
            "manifest_digest": row["manifest_digest"],
            "runtime_artifact_revision": row["runtime_artifact_revision"],
            "declarations": [
                {
                    "record_type_id": item[0]["record_type_id"],
                    "declaration_digest": item[0]["declaration_digest"],
                }
                for item in retained
            ],
            "compiler_id": first["compiler_id"],
            "layouts": [
                {"layout_digest": item[0]["layout_digest"], "definition_digest": digest(item[1])}
                for item in retained
            ],
        }
        if digest(facts) != row["request_digest"]:
            raise RecordSchemaUnavailable("Retained preparation identity differs.")
        self._events(
            row,
            phase="preparation",
            brane_key="preparation_brane_id",
            brane_type=PREPARATION_BRANE_TYPE,
            facts=facts,
        )
        return {item[0] for item in links}
