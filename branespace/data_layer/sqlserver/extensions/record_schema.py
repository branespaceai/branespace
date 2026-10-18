"""Inert SQL Server record DDL compiled from admitted field declarations."""

import re
from dataclasses import dataclass

from branespace.data_layer.domain_record_fields.layout import RecordLayoutUnsupported
from branespace.data_layer.domain_record_fields.preparation import build_schema_plan
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
)

_COLLATION = "Latin1_General_100_BIN2_UTF8"
_LENGTH_COLLATION = "Latin1_General_100_CI_AS_SC"


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value) is None:
        raise RecordLayoutUnsupported("Invalid generated SQL Server record identifier.")
    return "[" + value + "]"


def qualified(value):
    return "[__core__]." + identifier(value)


def literal(value):
    # Encoding also keeps declaration text out of SQL syntax. Binary comparisons
    # below deliberately retain trailing spaces, NULs and exact Unicode values.
    return "CONVERT(nvarchar(max),0x" + value.encode("utf-16le").hex() + ")"


def unicode_length_sql(value):
    # BIN2 counts UTF-16 units even with its UTF8 suffix on nvarchar. SC counts
    # supplementary characters once; the sentinel preserves trailing spaces.
    return f"(LEN(({value} COLLATE {_LENGTH_COLLATION})+N'#')-1)"


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str
    table: str
    columns: tuple = ()
    constraints: tuple = ()


class _Table:
    def __init__(self, name):
        self.name = name
        self.parts, self.columns, self.constraints = [], [], []

    def column(self, name, native, *, required=False):
        self.parts.append(identifier(name) + " " + native + (" NOT NULL" if required else " NULL"))
        self.columns.append((name, native, required))

    def constraint(self, kind, columns=(), *, target=None, target_columns=(), check=None):
        name = self.name + "_c" + str(len(self.constraints))
        keys = "(" + ",".join(map(identifier, columns)) + ")"
        if kind in {"P", "U"}:
            clause = ("PRIMARY KEY" if kind == "P" else "UNIQUE") + " NONCLUSTERED " + keys
        elif kind == "R":
            clause = (
                "FOREIGN KEY "
                + keys
                + " REFERENCES "
                + qualified(target)
                + "("
                + ",".join(map(identifier, target_columns))
                + ")"
            )
        else:
            assert kind == "C"
            # Native CHECK ordinarily accepts UNKNOWN. Every declared field
            # must satisfy its complete presence/value rule, including NULLs.
            clause = "CHECK (CASE WHEN (" + check + ") THEN 1 ELSE 0 END=1)"
        self.parts.append("CONSTRAINT " + identifier(name) + " " + clause)
        self.constraints.append((name, kind, tuple(columns), target, tuple(target_columns), check))

    def finish(self):
        return NativeRecordObject(
            self.name,
            "table",
            "CREATE TABLE " + qualified(self.name) + " (" + ",".join(self.parts) + ")",
            self.name,
            tuple(self.columns),
            tuple(self.constraints),
        )


def _text(size="max"):
    return f"NVARCHAR({size}) COLLATE {_COLLATION}"


def _binary(value):
    return "CONVERT(varbinary(max)," + value + ")"


def _exact_text(value, other):
    # A byte comparison alone must not equate a shorter value with zero padding.
    return (
        "(DATALENGTH("
        + value
        + ")=DATALENGTH("
        + other
        + ") AND "
        + _binary(value)
        + "="
        + _binary(other)
        + ")"
    )


def _scalar(table, field, *, reference):
    schema, value = field.schema, identifier(field.column)
    kind = schema["type"]
    native = (
        _text(512 if reference else "max")
        if kind == "string"
        else ("BIGINT" if kind == "integer" else "TINYINT")
    )
    table.column(field.column, native)
    if kind == "string":
        maximum = schema.get("maxLength")
        if maximum is None:
            maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
        valid = (
            f"{value} IS NOT NULL AND {unicode_length_sql(value)} "
            f"BETWEEN {schema.get('minLength', 0)} AND {maximum}"
        )
        if "enum" in schema:
            valid += (
                " AND (" + " OR ".join(_exact_text(value, literal(v)) for v in schema["enum"]) + ")"
            )
        if "const" in schema:
            valid += " AND " + _exact_text(value, literal(schema["const"]))
        if schema.get("unpadded"):
            whitespace = ",".join(_binary(literal(char)) for char in UNPADDED_WHITESPACE)
            for edge in ("LEFT", "RIGHT"):
                valid += " AND " + _binary(f"{edge}({value} COLLATE {_LENGTH_COLLATION},1)")
                valid += " NOT IN (" + whitespace + ")"
    elif kind == "null":
        valid = value + " IS NULL"
    else:
        valid = (
            value
            + " IS NOT NULL AND "
            + (
                f"{value} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
                if kind == "integer"
                else f"{value} IN (0,1)"
            )
        )
        if "const" in schema:
            valid += f" AND {value}={int(schema['const'])}"
    if field.presence_column:
        present = identifier(field.presence_column)
        valid = f"({present}=0 AND {value} IS NULL) OR ({present}=1 AND ({valid}))"
    table.constraint("C", check=valid)


def _deny_rows(predicate, message):
    return (
        "IF EXISTS (SELECT 1 FROM inserted n WHERE CASE WHEN ("
        + predicate
        + ") THEN 1 ELSE 0 END=0) THROW 50071,'"
        + message
        + "',1; "
    )


def _guard(table, checks):
    name = table + "_g"
    body = (
        " AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; "
        "IF EXISTS (SELECT 1 FROM deleted) THROW 50071,'Native record versions are immutable',1; "
        "IF NOT EXISTS (SELECT 1 FROM inserted) RETURN; "
        + checks
        + "UPDATE [__core__].[sqlserver_storage_changes] SET revision=revision+1 WHERE singleton=1; "
        "IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; "
        "DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; "
        "DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END"
    )
    return NativeRecordObject(
        name,
        "trigger",
        "CREATE TRIGGER "
        + qualified(name)
        + " ON "
        + qualified(table)
        + " AFTER INSERT,UPDATE,DELETE"
        + body,
        table,
    )


def record_schema_objects(layout, *, declarations):
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if layout not in declarations or any(
        item.plugin_id != layout.plugin_id for item in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    identity = layout.root.name + "_id"
    stable = _Table(identity)
    stable.column("record_id", _text(512), required=True)
    stable.constraint("P", ("record_id",))
    stable.constraint(
        "R", ("record_id",), target="resource_ownerships", target_columns=("resource_id",)
    )
    stable_guard = _deny_rows(
        "EXISTS (SELECT 1 FROM [__core__].[branes] b WHERE b.id=n.record_id AND "
        + _exact_text("b.brane_type", literal(layout.declaration.stable_brane_type))
        + ")",
        "Native record type differs",
    )
    objects = [stable.finish(), _guard(identity, stable_guard)]
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        built, checks = _Table(table.name), ""
        for key in table.keys:
            built.column(key, _text(512) if key == "version_id" else "BIGINT", required=True)
            if key != "version_id":
                built.constraint("C", check=identifier(key) + ">=0")
        built.constraint("P", table.keys)
        if table is layout.root:
            for col, native in (
                ("record_id", _text(512)),
                ("revision", "BIGINT"),
                ("content_object_id", _text(64)),
                ("lifecycle_event_id", _text(512)),
            ):
                built.column(col, native, required=True)
            built.constraint("C", check="revision>0")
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
            checks += _deny_rows(
                "EXISTS (SELECT 1 FROM [__core__].[branes] b WHERE b.id=n.version_id AND "
                + _exact_text("b.brane_type", literal(layout.declaration.version_brane_type))
                + ")",
                "Native record version type differs",
            )
        else:
            parent = tables[table.parent]
            built.constraint("R", parent.keys, target=parent.name, target_columns=parent.keys)
            extra = None
            if parent.kind == "array":
                extra = f"n.{identifier(table.keys[-1])}<p.item_count"
            else:
                field = next(field for field in parent.fields if field.child is table)
                if field.presence_column:
                    extra = f"p.{identifier(field.presence_column)}=1"
            if extra:
                match = " AND ".join(
                    f"p.{identifier(key)}=n.{identifier(key)}" for key in parent.keys
                )
                checks += _deny_rows(
                    f"EXISTS (SELECT 1 FROM {qualified(parent.name)} p WHERE {match} AND {extra})",
                    "Native record child membership differs",
                )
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
                "n.record_id"
                if table is layout.root
                else f"(SELECT record_id FROM {qualified(layout.root.name)} WHERE version_id=n.version_id)"
            )
            value = "n." + identifier(ref.column)
            checks += _deny_rows(
                f"{value} IS NULL OR EXISTS (SELECT 1 FROM [__core__].[resource_ownerships] source "
                "JOIN [__core__].[resource_ownerships] target ON target.principal_id=source.principal_id "
                "AND target.private_space_id=source.private_space_id "
                f"WHERE source.resource_id={owner_record} AND target.resource_id={value})",
                "Native record private reference differs",
            )
        if table.kind == "array":
            built.column("item_count", "BIGINT", required=True)
            built.constraint(
                "C",
                check=f"item_count BETWEEN {table.schema.get('minItems', 0)} AND {table.schema['maxItems']}",
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    built.column(field.presence_column, "TINYINT", required=True)
                    built.constraint("C", check=identifier(field.presence_column) + " IN (0,1)")
                if field.child is None:
                    reference = table is layout.root and any(
                        ref.column == field.column for ref in layout.references
                    )
                    _scalar(built, field, reference=reference)
        objects.extend((built.finish(), _guard(table.name, checks)))
    return tuple(objects)


def schema_plan(request):
    return build_schema_plan(request, record_schema_objects)
