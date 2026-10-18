"""Pure exact record-layout plans shared by native storage adapters."""

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)

from .layout import COMPILER_ID, compile_record_layout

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


def build_schema_plan(request, object_factory):
    if type(request) is not RecordSchemaRequest:
        raise RecordSchemaUnavailable("An exact native record request is required.")
    layouts = tuple(compile_record_layout(request.plugin_id, item) for item in request.declarations)
    materialization_layouts(layouts)  # Validate the dependency profile before any intent.
    return SchemaPlan(
        request,
        layouts,
        tuple(object_factory(layout, declarations=layouts) for layout in layouts),
    )


def materialization_layouts(layouts):
    pending, ordered = list(layouts), []
    while pending:
        available = {layout.declaration.record_type_id for layout in ordered}
        ready = [
            layout
            for layout in pending
            if all(
                ref.revision_column is None
                or ref.table != layout.root.name
                or ref.target_record_type_id in available
                or ref.target_record_type_id == layout.declaration.record_type_id
                for ref in layout.references
            )
        ]
        if not ready:
            raise RecordSchemaUnavailable(
                "Cyclic historical root-table dependencies are unsupported."
            )
        ordered.extend(ready)
        pending = [layout for layout in pending if layout not in ready]
    return tuple(ordered)
