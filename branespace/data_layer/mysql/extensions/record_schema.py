"""Inert MySQL native record tables and guards compiled from admitted declarations."""

import re
from dataclasses import dataclass

from branespace.data_layer.common.domain_record_fields.layout import RecordLayoutUnsupported
from branespace.data_layer.common.domain_record_fields.preparation import build_schema_plan
from branespace.data_layer.mysql.database.change_tracking import _GUARD_BODY
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
)


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) is None:
        raise RecordLayoutUnsupported("Invalid generated MySQL record identifier.")
    return "`" + value + "`"


def literal(value):
    # Binary comparison is explicit; neither session quoting modes nor collation
    # can reinterpret declaration text as SQL or ignore trailing characters.
    return "CONVERT(X'" + value.encode("utf-8").hex() + "' USING utf8mb4)"


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str
    table: str
    columns: tuple = ()
    constraints: tuple = ()
    indexes: tuple = ()
    body: str | None = None
    operation: str | None = None


class _Table:
    def __init__(self, name):
        self.name = name
        self.parts, self.columns, self.constraints, self.indexes = [], [], [], []

    def column(self, name, native, *, required=False):
        self.parts.append(identifier(name) + " " + native + (" NOT NULL" if required else " NULL"))
        self.columns.append((name, native, "NO" if required else "YES"))

    def constraint(self, kind, columns, *, target=None, target_columns=()):
        columns = tuple(columns)
        name = self.name + "_c" + str(len(self.constraints))
        keys = "(" + ",".join(map(identifier, columns)) + ")"
        if kind == "P":
            clause = "PRIMARY KEY " + keys
            name = "PRIMARY"
            self.indexes.append((name, columns, 0))
        elif kind == "U":
            clause = "UNIQUE KEY " + identifier(name) + keys
            self.indexes.append((name, columns, 0))
        else:
            assert kind == "R"
            clause = (
                "CONSTRAINT "
                + identifier(name)
                + " FOREIGN KEY "
                + keys
                + " REFERENCES "
                + identifier(target)
                + "("
                + ",".join(map(identifier, target_columns))
                + ")"
            )
            # Declare the finite FK index inventory ourselves. An existing
            # leftmost key already satisfies InnoDB's supporting-index rule.
            if not any(index[1][: len(columns)] == columns for index in self.indexes):
                self.parts.append("KEY " + identifier(name) + keys)
                self.indexes.append((name, columns, 1))
        self.parts.append(clause)
        self.constraints.append((name, kind, columns, target, tuple(target_columns)))

    def finish(self):
        return NativeRecordObject(
            self.name,
            "table",
            "CREATE TABLE "
            + identifier(self.name)
            + " ("
            + ",".join(self.parts)
            + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin",
            self.name,
            tuple(self.columns),
            tuple(self.constraints),
            tuple(self.indexes),
        )


def _deny(condition, message="Native record shape differs"):
    return (
        f"IF {condition} THEN SIGNAL SQLSTATE '45000' "
        f"SET MYSQL_ERRNO=20071,MESSAGE_TEXT='{message}'; END IF;"
    )


def _exists(query):
    return (
        "SELECT COUNT(*) INTO valid FROM "
        + query
        + ";"
        + _deny("valid<>1", "Native record reference differs")
    )


def _scalar(table, field, *, reference):
    schema, value = field.schema, "NEW." + identifier(field.column)
    kind = schema["type"]
    native = (
        "VARCHAR(512)"
        if reference
        else "LONGTEXT"
        if kind == "string"
        else "BIGINT"
        if kind == "integer"
        else "TINYINT"
    )
    table.column(field.column, native)
    if kind == "string":
        maximum = schema.get("maxLength")
        if maximum is None:
            maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
        valid = f"{value} IS NOT NULL AND CHAR_LENGTH({value}) BETWEEN {schema.get('minLength', 0)} AND {maximum}"
        if "enum" in schema:
            valid += (
                " AND ("
                + " OR ".join(
                    f"CAST({value} AS BINARY)=CAST({literal(v)} AS BINARY)" for v in schema["enum"]
                )
                + ")"
            )
        if "const" in schema:
            valid += f" AND CAST({value} AS BINARY)=CAST({literal(schema['const'])} AS BINARY)"
        if schema.get("unpadded"):
            whitespace = ",".join(
                "CAST(" + literal(char) + " AS BINARY)" for char in UNPADDED_WHITESPACE
            )
            for edge in ("LEFT", "RIGHT"):
                valid += f" AND CAST({edge}({value},1) AS BINARY) NOT IN ({whitespace})"
    elif kind == "null":
        valid = value + " IS NULL"
    else:
        valid = value + " IS NOT NULL AND "
        valid += (
            f"{value} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
            if kind == "integer"
            else f"{value} IN (0,1)"
        )
        if "const" in schema:
            valid += f" AND {value}={int(schema['const'])}"
    if field.presence_column:
        present = "NEW." + identifier(field.presence_column)
        valid = f"({present}=0 AND {value} IS NULL) OR ({present}=1 AND ({valid}))"
    # IS NOT TRUE also rejects SQL UNKNOWN, including unexpected NULLs.
    return _deny("(" + valid + ") IS NOT TRUE")


def _guards(table, checks):
    checks += _GUARD_BODY.removeprefix("BEGIN ").removesuffix(" END")
    result = []
    for operation, suffix in (("INSERT", "ins"), ("UPDATE", "upd"), ("DELETE", "del")):
        body = (
            "BEGIN DECLARE valid BIGINT; "
            + (
                checks
                if operation == "INSERT"
                else _deny("TRUE", "Native record versions are immutable")
            )
            + " END"
        )
        name = table + "_" + suffix
        result.append(
            NativeRecordObject(
                name,
                "trigger",
                "CREATE TRIGGER "
                + identifier(name)
                + " BEFORE "
                + operation
                + " ON "
                + identifier(table)
                + " FOR EACH ROW "
                + body,
                table,
                body=body,
                operation=operation,
            )
        )
    return tuple(result)


def record_schema_objects(layout, *, declarations):
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if layout not in declarations or any(
        item.plugin_id != layout.plugin_id for item in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    identity = layout.root.name + "_id"
    stable = _Table(identity)
    stable.column("record_id", "VARCHAR(512)", required=True)
    stable.constraint("P", ("record_id",))
    stable.constraint(
        "R", ("record_id",), target="resource_ownerships", target_columns=("resource_id",)
    )
    stable_guard = _exists(
        "branes WHERE id=NEW.record_id AND CAST(brane_type AS BINARY)=CAST("
        + literal(layout.declaration.stable_brane_type)
        + " AS BINARY)"
    )
    objects = [stable.finish(), *_guards(identity, stable_guard)]
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        built, guard = _Table(table.name), ""
        for key in table.keys:
            built.column(key, "VARCHAR(512)" if key == "version_id" else "BIGINT", required=True)
            if key != "version_id":
                guard += _deny("NEW." + identifier(key) + "<0")
        built.constraint("P", table.keys)
        if table is layout.root:
            for col, native in (
                ("record_id", "VARCHAR(512)"),
                ("revision", "BIGINT"),
                ("content_object_id", "VARCHAR(64)"),
                ("lifecycle_event_id", "VARCHAR(512)"),
            ):
                built.column(col, native, required=True)
            guard += _deny("NEW.revision<1")
            built.constraint("U", ("record_id", "revision"))
            built.constraint("R", ("record_id",), target=identity, target_columns=("record_id",))
            built.constraint("R", ("version_id",), target="branes", target_columns=("id",))
            built.constraint(
                "R",
                ("version_id", "content_object_id"),
                target="structured_content_references",
                target_columns=("brane_id", "object_id"),
            )
            built.constraint("R", ("lifecycle_event_id",), target="events", target_columns=("id",))
            guard += _exists(
                "branes WHERE id=NEW.version_id AND CAST(brane_type AS BINARY)=CAST("
                + literal(layout.declaration.version_brane_type)
                + " AS BINARY)"
            )
        else:
            parent = tables[table.parent]
            built.constraint("R", parent.keys, target=parent.name, target_columns=parent.keys)
            extra = None
            if parent.kind == "array":
                extra = f"NEW.{identifier(table.keys[-1])}<p.item_count"
            else:
                field = next(field for field in parent.fields if field.child is table)
                if field.presence_column:
                    extra = f"p.{identifier(field.presence_column)}=1"
            if extra:
                match = " AND ".join(
                    f"p.{identifier(key)}=NEW.{identifier(key)}" for key in parent.keys
                )
                guard += _exists(f"{identifier(parent.name)} p WHERE {match} AND {extra}")
        for ref in layout.references:
            if ref.table != table.name:
                continue
            target = by_type[ref.target_record_type_id].root.name
            columns_to_target, target_columns = (ref.column,), ("record_id",)
            if ref.revision_column is None:
                target += "_id"
            else:
                columns_to_target += (ref.revision_column,)
                target_columns += ("revision",)
            built.constraint("R", columns_to_target, target=target, target_columns=target_columns)
            owner_record = (
                "NEW.record_id"
                if table is layout.root
                else f"(SELECT record_id FROM {identifier(layout.root.name)} WHERE version_id=NEW.version_id)"
            )
            value = "NEW." + identifier(ref.column)
            guard += (
                f"IF {value} IS NOT NULL THEN "
                + _exists(
                    "resource_ownerships source JOIN resource_ownerships target "
                    "ON target.principal_id=source.principal_id "
                    "AND target.private_space_id=source.private_space_id "
                    f"WHERE source.resource_id={owner_record} AND target.resource_id={value}"
                )
                + " END IF;"
            )
        if table.kind == "array":
            built.column("item_count", "BIGINT", required=True)
            guard += _deny(
                f"NEW.item_count NOT BETWEEN {table.schema.get('minItems', 0)} AND {table.schema['maxItems']}"
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    built.column(field.presence_column, "TINYINT", required=True)
                    guard += _deny(f"NEW.{identifier(field.presence_column)} NOT IN (0,1)")
                if field.child is None:
                    reference = any(
                        ref.table == table.name and ref.column == field.column
                        for ref in layout.references
                    )
                    guard += _scalar(built, field, reference=reference)
        objects.extend((built.finish(), *_guards(table.name, guard)))
    return tuple(objects)


def schema_plan(request):
    return build_schema_plan(request, record_schema_objects)


def preparation_facts(plan):
    from branespace.kernel.domain.extensions.domain_records import (
        domain_record_declaration_manifest_value,
    )

    return {
        **plan.facts,
        "native_declarations": [
            domain_record_declaration_manifest_value(value) for value in plan.request.declarations
        ],
    }


def plan_from_facts(facts):
    """Recover inert declarations through the same closed parser; never execute SQL from facts."""
    from branespace.kernel.domain.domain_records.storage import (
        RecordSchemaRequest,
        RecordSchemaUnavailable,
    )
    from branespace.kernel.domain.extensions.domain_records import (
        parse_domain_record_type_declarations,
    )

    try:
        definitions = facts["native_declarations"]
        declarations = parse_domain_record_type_declarations(
            definitions,
            brane_types=tuple(
                value[key]
                for value in definitions
                for key in ("stable_brane_type", "version_brane_type")
            ),
            relation_types=tuple(
                value[key]
                for value in definitions
                for key in ("has_version_relation_type", "version_content_relation_type")
            )
            + tuple(
                ref["relation_type"]
                for value in definitions
                for ref in value.get("record_references", ())
            ),
            event_types=tuple(
                value[key]
                for value in definitions
                for key in ("created_event_type", "replaced_event_type", "tombstoned_event_type")
            ),
        )
        return schema_plan(
            RecordSchemaRequest(
                facts["plugin_id"],
                facts["plugin_version"],
                facts["manifest_digest"],
                facts["runtime_artifact_revision"],
                declarations,
            )
        )
    except ValueError, TypeError, KeyError, AttributeError:
        raise RecordSchemaUnavailable("Native record recovery declaration is invalid.") from None
