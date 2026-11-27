"""Pure native schema construction, called only by separate maintenance custody.

Returning a plan performs no DDL and is not proof that a schema is prepared.
Catalog intent/reconciliation and runtime grants must surround its application.
"""

import re
from dataclasses import dataclass

from branespace.data_layer.common.domain_record_fields.layout import (
    RecordLayout,
    RecordLayoutUnsupported,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
)


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str


def identifier(name):
    if type(name) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name) is None:
        raise RecordLayoutUnsupported("Invalid generated native record identifier.")
    return '"' + name + '"'


def text_literal(value):
    return "CAST(X'" + value.encode("utf-8").hex() + "' AS TEXT)"


def unicode_length_sql(column):
    # SQLite length(TEXT) stops at NUL. In valid UTF-8, replacing hex 00 by 01
    # changes only ASCII control bytes, including a nibble-boundary 0x0? to
    # 0x1?; it preserves code-point count and removes every NUL. Stored text
    # is untouched. This profile requires native hex/unhex, without a UDF.
    return f"length(CAST(unhex(replace(hex({column}),'00','01')) AS TEXT))"


def _scalar_check(field):
    schema, column = field.schema, identifier(field.column)
    kind = schema["type"]
    if kind == "null":
        return "BLOB", f"{column} IS NULL"
    native = "TEXT" if kind == "string" else "INTEGER"
    parts = [f"{column} IS NOT NULL", f"typeof({column})='{native.lower()}'"]
    if kind == "string":
        maximum = schema.get("maxLength")
        if maximum is None:
            maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
        parts.append(
            f"{unicode_length_sql(column)} BETWEEN {schema.get('minLength', 0)} AND {maximum}"
        )
        if "enum" in schema:
            parts.append(f"{column} IN ({','.join(map(text_literal, schema['enum']))})")
        if schema.get("unpadded"):
            parts.append(f"{column}=trim({column},{text_literal(UNPADDED_WHITESPACE)})")
    elif kind == "integer":
        parts.append(
            f"{column} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
        )
    else:
        parts.append(f"{column} IN (0,1)")
    if "const" in schema:
        value = text_literal(schema["const"]) if kind == "string" else str(int(schema["const"]))
        parts.append(f"{column}={value}")
    return native, " AND ".join(parts)


def record_schema_objects(layout: RecordLayout, *, declarations: tuple[RecordLayout, ...]):
    """Build exact same-owner tables/FKs; no caller SQL or unchecked identifiers."""
    if (
        type(layout) is not RecordLayout
        or type(declarations) is not tuple
        or any(
            type(item) is not RecordLayout or item.plugin_id != layout.plugin_id
            for item in declarations
        )
        or len({item.declaration.record_type_id for item in declarations}) != len(declarations)
        or layout not in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if any(reference.target_record_type_id not in by_type for reference in layout.references):
        raise RecordLayoutUnsupported("Native record target declaration is missing.")
    objects = []
    identity_name = layout.root.name + "_id"
    identity = identifier(identity_name)
    objects.append(
        NativeRecordObject(
            identity_name,
            "table",
            f"CREATE TABLE {identity} ("
            "record_id TEXT PRIMARY KEY NOT NULL REFERENCES resource_ownerships(resource_id)) STRICT",
        )
    )
    guard_name = identity_name + "_g"
    objects.append(
        NativeRecordObject(
            guard_name,
            "trigger",
            f"CREATE TRIGGER {identifier(guard_name)} "
            f"BEFORE INSERT ON {identity} WHEN NOT EXISTS (SELECT 1 FROM branes WHERE id=NEW.record_id "
            f"AND brane_type={text_literal(layout.declaration.stable_brane_type)}) "
            "BEGIN SELECT RAISE(ABORT,'Native record type mismatch'); END",
        )
    )
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        columns = [
            f"{identifier(key)} {'TEXT' if key == 'version_id' else 'INTEGER'} NOT NULL"
            + ("" if key == "version_id" else f" CHECK ({identifier(key)}>=0)")
            for key in table.keys
        ]
        constraints = [f"PRIMARY KEY ({','.join(map(identifier, table.keys))})"]
        if table is layout.root:
            columns += [
                "record_id TEXT NOT NULL",
                "revision INTEGER NOT NULL CHECK (revision>0)",
                "content_object_id TEXT NOT NULL",
                "lifecycle_event_id TEXT NOT NULL",
            ]
            constraints += [
                "UNIQUE (record_id,revision)",
                f"FOREIGN KEY(record_id) REFERENCES {identity}(record_id)",
                "FOREIGN KEY(version_id) REFERENCES branes(id)",
                "FOREIGN KEY(version_id,content_object_id) "
                "REFERENCES structured_content_references(brane_id,object_id)",
                "FOREIGN KEY(lifecycle_event_id) REFERENCES events(id)",
            ]
        else:
            parent = tables[table.parent]
            keys = ",".join(map(identifier, parent.keys))
            constraints.append(f"FOREIGN KEY({keys}) REFERENCES {identifier(parent.name)}({keys})")
        for reference in layout.references:
            if reference.table != table.name:
                continue
            target = by_type[reference.target_record_type_id].root.name
            columns_to_target = [identifier(reference.column)]
            target_columns = "record_id"
            if reference.revision_column is None:
                target += "_id"
            else:
                columns_to_target.append(identifier(reference.revision_column))
                target_columns += ",revision"
            constraints.append(
                f"FOREIGN KEY({','.join(columns_to_target)}) REFERENCES {identifier(target)}({target_columns})"
            )
        if table.kind == "array":
            columns.append(
                f"item_count INTEGER NOT NULL CHECK (item_count BETWEEN {table.schema.get('minItems', 0)} "
                f"AND {table.schema['maxItems']})"
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    present = identifier(field.presence_column)
                    columns.append(f"{present} INTEGER NOT NULL CHECK ({present} IN (0,1))")
                if field.child is None:
                    native, check = _scalar_check(field)
                    columns.append(f"{identifier(field.column)} {native}")
                    if field.presence_column:
                        check = f"({present}=0 AND {identifier(field.column)} IS NULL) OR ({present}=1 AND ({check}))"
                    constraints.append(f"CHECK ({check})")
        objects.append(
            NativeRecordObject(
                table.name,
                "table",
                f"CREATE TABLE {identifier(table.name)} ({','.join(columns + constraints)}) STRICT",
            )
        )
    # Native owner equality complements type FKs; active-target and current
    # authority admission still belongs to the host writer transaction.
    checks = [
        f"NOT EXISTS (SELECT 1 FROM branes WHERE id=NEW.version_id AND "
        f"brane_type={text_literal(layout.declaration.version_brane_type)})"
    ]
    for reference in layout.references:
        if reference.table != layout.root.name:
            continue
        value = "NEW." + identifier(reference.column)
        checks.append(
            f"({value} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM resource_ownerships source "
            "JOIN resource_ownerships target ON target.principal_id=source.principal_id "
            f"AND target.private_space_id=source.private_space_id WHERE source.resource_id=NEW.record_id "
            f"AND target.resource_id={value}))"
        )
    guard_name = layout.root.name + "_g"
    objects.append(
        NativeRecordObject(
            guard_name,
            "trigger",
            f"CREATE TRIGGER {identifier(guard_name)} "
            f"BEFORE INSERT ON {identifier(layout.root.name)} WHEN {' OR '.join(checks)} "
            "BEGIN SELECT RAISE(ABORT,'Native record reference mismatch'); END",
        )
    )
    for table in layout.tables:
        if table is layout.root:
            continue
        child_checks = []
        for reference in layout.references:
            if reference.table == table.name:
                child_checks.append(
                    "NOT EXISTS (SELECT 1 FROM resource_ownerships source "
                    "JOIN resource_ownerships target ON target.principal_id=source.principal_id "
                    "AND target.private_space_id=source.private_space_id "
                    f"JOIN {identifier(layout.root.name)} parent ON parent.record_id=source.resource_id "
                    f"WHERE parent.version_id=NEW.version_id AND target.resource_id=NEW.{identifier(reference.column)})"
                )
        if child_checks:
            name = table.name + "_r"
            objects.append(
                NativeRecordObject(
                    name,
                    "trigger",
                    f"CREATE TRIGGER {identifier(name)} BEFORE INSERT ON {identifier(table.name)} "
                    f"WHEN {' OR '.join(child_checks)} "
                    "BEGIN SELECT RAISE(ABORT,'Native record reference owner differs'); END",
                )
            )
    from branespace.data_layer.sqlite.transactions.change_tracking import trigger_name, trigger_sql

    clocks = tuple(
        NativeRecordObject(trigger_name(name, action), "trigger", trigger_sql(name, action))
        for name in (identity_name, *tables)
        for action in ("INSERT", "UPDATE", "DELETE")
    )
    return (*objects, *mutation_guards(layout), *clocks)


def mutation_guards(layout):
    """Immutable versions/children and bounded parent membership use native guards."""
    guards = []
    tables = {table.name: table for table in layout.tables}
    for name in (layout.root.name + "_id", *tables):
        for action, suffix in (("UPDATE", "u"), ("DELETE", "d")):
            guard = name + "_" + suffix
            guards.append(
                NativeRecordObject(
                    guard,
                    "trigger",
                    f"CREATE TRIGGER {identifier(guard)} BEFORE {action} ON {identifier(name)} "
                    "BEGIN SELECT RAISE(ABORT,'Native record versions are immutable'); END",
                )
            )
    for table in layout.tables:
        if table.parent is None:
            continue
        parent = tables[table.parent]
        extra = None
        if parent.kind == "array":
            extra = f"NEW.{identifier(table.keys[-1])}<p.item_count"
        else:
            field = next(field for field in parent.fields if field.child is table)
            if field.presence_column:
                extra = f"p.{identifier(field.presence_column)}=1"
        if extra is not None:
            match = " AND ".join(
                f"p.{identifier(key)}=NEW.{identifier(key)}" for key in parent.keys
            )
            name = table.name + "_g"
            guards.append(
                NativeRecordObject(
                    name,
                    "trigger",
                    f"CREATE TRIGGER {identifier(name)} BEFORE INSERT ON {identifier(table.name)} "
                    f"WHEN NOT EXISTS (SELECT 1 FROM {identifier(parent.name)} p WHERE {match} AND {extra}) "
                    "BEGIN SELECT RAISE(ABORT,'Native record child membership differs'); END",
                )
            )
    return tuple(guards)
