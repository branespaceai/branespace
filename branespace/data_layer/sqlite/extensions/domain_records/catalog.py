"""Exact native catalog plans and canonical preparation receipt readback."""

import hashlib
from dataclasses import dataclass

from branespace.data_layer.domain_record_fields.layout import COMPILER_ID, compile_record_layout
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaReceipt,
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)

from .field_schema import record_schema_objects

EVENT_SOURCE = "kernel.storage.plugin_record_schema"
LAYOUT_BRANE_TYPE = "kernel.plugin.record_schema_layout"
PREPARATION_BRANE_TYPE = "kernel.plugin.record_schema_preparation"


def digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def object_facts(objects):
    return [
        {
            "name": item.name,
            "kind": item.kind,
            "definition_digest": "sha256:" + hashlib.sha256(item.sql.encode()).hexdigest(),
        }
        for item in objects
    ]


def layout_facts(layout, objects):
    return {
        "plugin_id": layout.plugin_id,
        "record_type_id": layout.declaration.record_type_id,
        "declaration_digest": layout.declaration_digest,
        "compiler_id": COMPILER_ID,
        "layout_digest": layout.layout_digest,
        "root_table": layout.root.name,
        "objects": object_facts(objects),
    }


@dataclass(frozen=True, slots=True)
class SchemaPlan:
    request: RecordSchemaRequest
    layouts: tuple
    objects: tuple

    @property
    def facts(self):
        return {
            **self.request.facts,
            "compiler_id": COMPILER_ID,
            "layouts": [
                {
                    "layout_digest": layout.layout_digest,
                    "definition_digest": digest(layout_facts(layout, objects)),
                }
                for layout, objects in zip(self.layouts, self.objects, strict=True)
            ],
        }

    @property
    def digest(self):
        return digest(self.facts)


def schema_plan(request):
    if type(request) is not RecordSchemaRequest:
        raise RecordSchemaUnavailable("An exact native record request is required.")
    layouts = tuple(compile_record_layout(request.plugin_id, item) for item in request.declarations)
    return SchemaPlan(
        request,
        layouts,
        tuple(record_schema_objects(layout, declarations=layouts) for layout in layouts),
    )


def inspect_objects(connection, objects, *, allow_missing=False):
    """No prefix admission or adoption of merely existing tables."""
    observed = connection.execute(
        "SELECT name,type,sql FROM sqlite_schema WHERE name IN ("
        + ",".join("?" for _ in objects)
        + ")",
        tuple(item.name for item in objects),
    ).fetchall()
    actual = {row[0]: (row[1], row[2]) for row in observed}
    expected = {item.name: (item.kind, item.sql) for item in objects}
    if any(actual[name] != expected[name] for name in actual) or (
        not allow_missing and actual != expected
    ):
        raise RecordSchemaUnavailable("Native record catalog differs from its exact plan.")
    tables = tuple(item.name for item in objects if item.kind == "table")
    related = connection.execute(
        "SELECT name FROM sqlite_schema WHERE sql IS NOT NULL AND tbl_name IN ("
        + ",".join("?" for _ in tables)
        + ")",
        tables,
    ).fetchall()
    if any(row[0] not in expected for row in related):
        raise RecordSchemaUnavailable("Native record catalog contains an unexplained dependent.")
    return frozenset(actual)


class SchemaCatalog:
    def __init__(self, connection):
        self._connection = connection
        self.events = SQLiteEventStore(connection)

    def require_transaction(self):
        if not self._connection.in_transaction:
            raise RecordSchemaUnavailable("Native record catalog requires a coherent transaction.")

    def verify_event(self, event_id, *, phase, brane_id, facts):
        event = self.events.get_event(event_id)
        payload = {"brane_id": brane_id, **facts}
        if (
            event is None
            or event.source != EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or event.event_type != EVENT_SOURCE + "." + phase + ".v1"
            or canonical_json_bytes(event.payload) != canonical_json_bytes(payload)
        ):
            raise RecordSchemaUnavailable("Native record receipt contradicts its canonical event.")
        return event

    def _verify_brane(self, brane_id, brane_type):
        row = self._connection.execute(
            "SELECT 1 FROM branes WHERE id=? AND brane_type=?", (brane_id, brane_type)
        ).fetchone()
        if row is None:
            raise RecordSchemaUnavailable("Native record schema brane is unavailable.")

    def layout(self, layout, objects):
        self.require_transaction()
        row = self._connection.execute(
            "SELECT declaring_plugin_id,record_type_id,declaration_digest,compiler_id,root_table,"
            "layout_brane_id,intent_event_id,completion_event_id FROM plugin_record_field_layouts "
            "WHERE layout_digest=?",
            (layout.layout_digest,),
        ).fetchone()
        if row is None:
            return None
        if tuple(row[:5]) != (
            layout.plugin_id,
            layout.declaration.record_type_id,
            layout.declaration_digest,
            COMPILER_ID,
            layout.root.name,
        ):
            raise RecordSchemaUnavailable("Native record layout identity differs.")
        expected = tuple(
            (index, item["name"], item["kind"], item["definition_digest"])
            for index, item in enumerate(object_facts(objects))
        )
        actual = self._connection.execute(
            "SELECT ordinal,object_name,object_kind,definition_digest FROM plugin_record_field_objects "
            "WHERE layout_digest=? ORDER BY ordinal",
            (layout.layout_digest,),
        ).fetchall()
        if tuple(map(tuple, actual)) != expected:
            raise RecordSchemaUnavailable("Native record object roster differs.")
        self._verify_brane(row[5], LAYOUT_BRANE_TYPE)
        entered = self.verify_event(
            row[6], phase="layout_entered", brane_id=row[5], facts=layout_facts(layout, objects)
        )
        if row[7] is not None:
            settled = self.verify_event(
                row[7], phase="layout_settled", brane_id=row[5], facts=layout_facts(layout, objects)
            )
            if settled.sequence <= entered.sequence:
                raise RecordSchemaUnavailable("Native record receipt order differs.")
        return row[5], row[7]

    def preparation(self, plan):
        self.require_transaction()
        row = self._connection.execute(
            "SELECT declaring_plugin_id,plugin_version,manifest_digest,runtime_artifact_revision,"
            "preparation_brane_id,intent_event_id,completion_event_id FROM plugin_record_schema_preparations "
            "WHERE request_digest=?",
            (plan.digest,),
        ).fetchone()
        if row is None:
            return None
        request = plan.request
        if tuple(row[:4]) != (
            request.plugin_id,
            request.plugin_version,
            request.manifest_digest,
            request.runtime_artifact_revision,
        ):
            raise RecordSchemaUnavailable("Native record preparation identity differs.")
        actual = self._connection.execute(
            "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
            "WHERE request_digest=? ORDER BY ordinal",
            (plan.digest,),
        ).fetchall()
        if tuple(map(tuple, actual)) != tuple(
            (layout.layout_digest, index) for index, layout in enumerate(plan.layouts)
        ):
            raise RecordSchemaUnavailable("Native record preparation roster differs.")
        self._verify_brane(row[4], PREPARATION_BRANE_TYPE)
        entered = self.verify_event(
            row[5], phase="preparation_entered", brane_id=row[4], facts=plan.facts
        )
        if row[6] is not None:
            settled = self.verify_event(
                row[6], phase="preparation_settled", brane_id=row[4], facts=plan.facts
            )
            if settled.sequence <= entered.sequence:
                raise RecordSchemaUnavailable("Native record preparation event order differs.")
        return row[4], row[6]

    def require_prepared(self, request):
        plan = schema_plan(request)
        current = self.preparation(plan)
        if current is None or current[1] is None:
            raise RecordSchemaUnavailable("Native record schema preparation is required.")
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            if state is None or state[1] is None:
                raise RecordSchemaUnavailable("Native record field preparation is unsettled.")
            inspect_objects(self._connection, objects)
        return RecordSchemaReceipt(request.digest, current[1])
