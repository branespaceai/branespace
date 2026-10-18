"""Finite, domain-neutral field/child layout; no SQL or declaration-time effects."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError as RecordFieldsIntegrityError,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordReferenceDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
    domain_record_declaration_manifest_value,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

COMPILER_ID = "branespace.native_record_fields.v1"
MAX_LAYOUT_TABLES = 128


class RecordLayoutUnsupported(ValueError):
    """The exact declaration cannot be represented by this finite layout."""


@dataclass(frozen=True, slots=True)
class Field:
    name: str | None
    column: str
    presence_column: str | None
    schema: Mapping[str, Any]
    child: Table | None = None


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    kind: str
    keys: tuple[str, ...]
    fields: tuple[Field, ...]
    parent: str | None
    schema: Mapping[str, Any]

    @property
    def value_columns(self) -> tuple[str, ...]:
        if self.kind == "array":
            return ("item_count",)
        return tuple(
            name
            for field in self.fields
            for name in (
                *((field.presence_column,) if field.presence_column else ()),
                *((field.column,) if field.child is None else ()),
            )
        )


@dataclass(frozen=True, slots=True)
class Reference:
    column: str
    target_record_type_id: str
    relation_type: str
    table: str
    revision_column: str | None = None


@dataclass(frozen=True, slots=True)
class RecordLayout:
    plugin_id: str
    declaration: DomainRecordTypeDeclaration
    declaration_digest: str
    layout_digest: str
    root: Table
    tables: tuple[Table, ...]
    references: tuple[Reference, ...]


def compile_record_layout(plugin_id: str, declaration: DomainRecordTypeDeclaration) -> RecordLayout:
    """Consume a validated inert declaration; never infer fields or business keys.

    Physical table identities bind the exact owner, declaration and compiler.
    Native adapters still own DDL, catalog reconciliation, keys to Core's graph,
    transaction/owner fences and native constraint enforcement.
    """
    digest = domain_record_declaration_digest(plugin_id, declaration)
    layout_digest = hashlib.sha256(
        canonical_json_bytes({"compiler": COMPILER_ID, "declaration_digest": digest})
    ).hexdigest()
    tables: list[Table] = []
    by_path = {}
    allocated = 0

    def build(schema, path, parent, keys):
        nonlocal allocated
        allocated += 1
        if allocated > MAX_LAYOUT_TABLES:
            raise RecordLayoutUnsupported("Record shape exceeds the native table budget.")
        identity = hashlib.sha256(
            canonical_json_bytes({"layout": layout_digest, "path": list(path)})
        ).digest()
        # Full SHA-256 in base32 fits all admitted native identifier limits.
        name = "dr_" + base64.b32encode(identity).decode("ascii").rstrip("=").lower()
        kind = schema["type"]
        fields = []
        if kind == "array":
            if "maxItems" not in schema:
                raise RecordLayoutUnsupported("Native array fields require a finite bound.")
            child = build(schema["items"], (*path, None), name, (*keys, f"i{len(keys) - 1}"))
            fields.append(Field(None, "", None, schema["items"], child))
        else:
            properties = (
                sorted(schema["properties"].items()) if kind == "object" else [(None, schema)]
            )
            required = schema["required"] if kind == "object" else (None,)
            for index, (field_name, field_schema) in enumerate(properties):
                column = f"f{index}"
                presence = None if field_name in required else f"p{index}"
                child = None
                if field_schema["type"] in {"object", "array"}:
                    child = build(field_schema, (*path, field_name), name, keys)
                else:
                    _require_scalar(field_schema)
                fields.append(Field(field_name, column, presence, field_schema, child))
        table = Table(name, kind, keys, tuple(fields), parent, schema)
        tables.append(table)
        by_path[path] = table
        return table

    # The declaration digest uses this canonical schema. Compile the same shape
    # so equivalent enum order and persisted declarations produce identical DDL.
    schema = freeze_json_like(
        domain_record_declaration_manifest_value(declaration)["record_schema"]
    )
    root = build(schema, (), None, ("version_id",))
    references = []
    for reference in declaration.record_references:
        if type(reference) is DomainRecordReferenceDeclaration:
            source, name, revision_name = root, reference.field, None
        else:
            source = by_path[reference.record_id_path[:-1]]
            name, revision_name = reference.record_id_path[-1], reference.revision_path[-1]
        fields_by_name = {field.name: field for field in source.fields}
        references.append(
            Reference(
                fields_by_name[name].column,
                reference.target_record_type_id,
                reference.relation_type,
                source.name,
                None if revision_name is None else fields_by_name[revision_name].column,
            )
        )
    return RecordLayout(
        plugin_id,
        declaration,
        digest,
        "sha256:" + layout_digest,
        root,
        # Parents precede children; a shared array position is part of the key.
        tuple(reversed(tables)),
        tuple(references),
    )


def _require_scalar(schema):
    kind = schema["type"]
    if kind == "string" and not any(key in schema for key in ("maxLength", "enum", "const")):
        raise RecordLayoutUnsupported("Native text fields require a finite bound.")
    if kind not in {"string", "integer", "boolean", "null"}:
        raise RecordLayoutUnsupported("Record field shape is unsupported.")
