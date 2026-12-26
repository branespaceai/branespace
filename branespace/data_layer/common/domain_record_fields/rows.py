"""Lossless typed rows for native adapters, without JSON/EAV field storage."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import RecordVersion, RecordVersionKey
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
    validate_domain_record_document,
)

from .layout import RecordFieldsIntegrityError, RecordLayout, Table

MAX_FIELD_ROWS = 65_536
VERSION_COLUMNS = (
    "record_id",
    "revision",
    "version_id",
    "content_object_id",
    "lifecycle_event_id",
)


@dataclass(frozen=True, slots=True)
class FieldRow:
    table: str
    positions: tuple[int, ...]
    values: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class RecordFieldRows:
    layout_digest: str
    rows: tuple[FieldRow, ...]


def with_version_columns(
    columns: tuple[str, ...], values: tuple[Any, ...], version: RecordVersion
) -> tuple[tuple[str, ...], tuple[Any, ...]]:
    """Append root metadata after the native version key and field values."""
    columns += ("record_id", "revision", "content_object_id", "lifecycle_event_id")
    values += (
        version.record_id,
        version.revision,
        version.content_object_id,
        version.lifecycle_event_id,
    )
    return columns, values


def require_version_root(root: Mapping[str, Any] | None, version: RecordVersionKey) -> None:
    if root is None or tuple(
        root[name] for name in ("record_id", "revision", "content_object_id")
    ) != (
        version.record_id,
        version.revision,
        version.content_object_id,
    ):
        raise RecordFieldsIntegrityError("Native record version coordinate differs.")


def content_identity(layout: RecordLayout, document: Mapping[str, Any]) -> str:
    """Hash the existing exact canonical envelope; never decode a saved document."""
    return hashlib.sha256(
        canonical_json_bytes(
            {"record_schema_id": layout.declaration.record_schema_id, "value": document}
        )
    ).hexdigest()


def decompose_record(layout: RecordLayout, document: Mapping[str, Any]) -> RecordFieldRows:
    """Validate first, then produce per-shape scalar columns and keyed child rows."""
    value = validate_domain_record_document(layout.declaration, document)
    rows: list[FieldRow] = []

    def visit(table, current, positions):
        if len(rows) >= MAX_FIELD_ROWS:
            raise RecordFieldsIntegrityError("Native record row budget exceeded.")
        if table.kind == "array":
            rows.append(FieldRow(table.name, positions, (len(current),)))
            for index, item in enumerate(current):
                visit(table.fields[0].child, item, (*positions, index))
            return
        values = []
        children = []
        for field in table.fields:
            present = table.kind != "object" or field.name in current
            item = current[field.name] if present and table.kind == "object" else current
            if field.presence_column is not None:
                values.append(int(present))
            if field.child is None:
                values.append(
                    int(item)
                    if present and field.schema["type"] == "boolean"
                    else item
                    if present
                    else None
                )
            elif present:
                children.append((field.child, item))
        rows.append(FieldRow(table.name, positions, tuple(values)))
        for child, item in children:
            visit(child, item, positions)

    visit(layout.root, value, ())
    return RecordFieldRows(layout.layout_digest, tuple(rows))


def reconstruct_record(
    layout: RecordLayout, fields: RecordFieldRows, *, expected_content_identity: str
) -> Mapping[str, Any]:
    """Read complete fields or fail; missing, extra and substituted rows never fall back."""
    if (
        type(fields) is not RecordFieldRows
        or fields.layout_digest != layout.layout_digest
        or type(fields.rows) is not tuple
        or len(fields.rows) > MAX_FIELD_ROWS
    ):
        raise RecordFieldsIntegrityError("Native record layout does not match.")
    tables = {table.name: table for table in layout.tables}
    rows = {}
    for row in fields.rows:
        if type(row) is not FieldRow or type(row.table) is not str or row.table not in tables:
            raise RecordFieldsIntegrityError("Native record contains an undeclared row.")
        table = tables[row.table]
        if (
            type(row.positions) is not tuple
            or len(row.positions) != len(table.keys) - 1
            or any(type(index) is not int or index < 0 for index in row.positions)
            or type(row.values) is not tuple
            or len(row.values) != len(table.value_columns)
        ):
            raise RecordFieldsIntegrityError("Native record row shape is invalid.")
        key = (row.table, row.positions)
        if key in rows:
            raise RecordFieldsIntegrityError("Native record contains duplicate keys.")
        rows[key] = row.values
    consumed = set()

    def visit(table: Table, positions):
        key = (table.name, positions)
        if key not in rows:
            raise RecordFieldsIntegrityError("Native record is missing required fields.")
        consumed.add(key)
        values = iter(rows[key])
        if table.kind == "array":
            count = next(values)
            if (
                type(count) is not int
                or not table.schema.get("minItems", 0) <= count <= table.schema["maxItems"]
            ):
                raise RecordFieldsIntegrityError("Native array cardinality is invalid.")
            return [visit(table.fields[0].child, (*positions, index)) for index in range(count)]
        result = {}
        scalar = None
        for field in table.fields:
            presence = next(values) if field.presence_column else 1
            if type(presence) is not int or presence not in (0, 1):
                raise RecordFieldsIntegrityError("Native field presence is invalid.")
            if field.child is not None:
                item = visit(field.child, positions) if presence else None
            else:
                item = next(values)
                if not presence:
                    if item is not None:
                        raise RecordFieldsIntegrityError("Absent native field contains data.")
                else:
                    item = _decode_scalar(field.schema["type"], item)
            if table.kind == "object":
                if presence:
                    result[field.name] = item
            else:
                scalar = item
        return result if table.kind == "object" else scalar

    document = visit(layout.root, ())
    if len(consumed) != len(rows):
        raise RecordFieldsIntegrityError("Native record contains orphan or excess child rows.")
    try:
        validated = validate_domain_record_document(layout.declaration, document)
        identity = content_identity(layout, validated)
    except (DomainRecordValidationError, ValueError, TypeError) as exc:
        raise RecordFieldsIntegrityError("Native record violates its exact declaration.") from exc
    if identity != expected_content_identity:
        raise RecordFieldsIntegrityError("Native record content identity differs.")
    return validated


def _decode_scalar(kind, value):
    if kind == "boolean" and type(value) is int and value in (0, 1):
        return bool(value)
    if kind == "integer" and type(value) is int:
        return value
    if kind == "string" and type(value) is str:
        return value
    if kind == "null" and value is None:
        return None
    raise RecordFieldsIntegrityError("Native record scalar type is invalid.")
