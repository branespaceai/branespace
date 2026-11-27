"""Inert Oracle record DDL and exact catalog expectations owned by the adapter.

Text fields use CLOB scalars so empty strings remain distinct from SQL NULL.
Declared record references use native character keys. No document is serialized
into these tables; nested objects and ordered arrays have their own relations.
"""

import re
from dataclasses import dataclass

from branespace.data_layer.common.domain_record_fields.layout import RecordLayoutUnsupported
from branespace.data_layer.common.domain_record_fields.preparation import build_schema_plan
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
)


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", value) is None:
        raise RecordLayoutUnsupported("Invalid generated Oracle record identifier.")
    return '"' + value.upper() + '"'


def literal(value):
    """A bounded UTF-8 value cannot introduce SQL tokens, quotes or delimiters."""
    if not value:
        return "TO_CLOB(EMPTY_CLOB())"
    return "||".join(
        "TO_CLOB(UTL_I18N.RAW_TO_CHAR(HEXTORAW('"
        + value[index : index + 400].encode("utf-8").hex()
        + "'),'AL32UTF8'))"
        for index in range(0, len(value), 400)
    )


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str
    table: str
    columns: tuple = ()
    constraints: tuple = ()
    body: str | None = None


class _Table:
    def __init__(self, name):
        self.name = name.upper()
        self.parts, self.columns, self.constraints = [], [], []

    def column(self, name, native, *, required=False):
        name = name.upper()
        part = identifier(name) + " " + native
        if required:
            constraint = self.name + "_C" + str(len(self.constraints))
            part += f" CONSTRAINT {identifier(constraint)} NOT NULL"
            self.constraints.append((constraint, "C", (name,), name + " IS NOT NULL", None, ()))
        self.parts.append(part)
        self.columns.append((name, native, "N" if required else "Y"))

    def constraint(self, kind, columns=(), *, condition=None, target=None, target_columns=()):
        name = self.name + "_C" + str(len(self.constraints))
        columns = tuple(value.upper() for value in columns)
        target = target.upper() if target else None
        target_columns = tuple(value.upper() for value in target_columns)
        clause = f"CONSTRAINT {identifier(name)} "
        if kind == "C":
            clause += "CHECK (" + condition + ")"
        else:
            clause += {"P": "PRIMARY KEY", "U": "UNIQUE", "R": "FOREIGN KEY"}[kind]
            clause += "(" + ",".join(map(identifier, columns)) + ")"
            if kind == "R":
                clause += (
                    f" REFERENCES {identifier(target)}({','.join(map(identifier, target_columns))})"
                )
        self.parts.append(clause)
        self.constraints.append((name, kind, columns, condition, target, target_columns))

    def finish(self):
        return NativeRecordObject(
            self.name,
            "table",
            f"CREATE TABLE {identifier(self.name)} ({','.join(self.parts)})",
            self.name,
            tuple(self.columns),
            tuple(self.constraints),
        )


def _deny(condition, message="Native record shape differs"):
    return f"IF {condition} THEN RAISE_APPLICATION_ERROR(-20071,'{message}'); END IF;"


def _exists(query, message="Native record reference differs"):
    return "SELECT COUNT(*) INTO valid FROM " + query + ";" + _deny("valid<>1", message)


_TEXT_PROCEDURE = """
PROCEDURE require_text(value CLOB,minimum_chars NUMBER,maximum_chars NUMBER) IS
    offset_value PLS_INTEGER:=1; chars PLS_INTEGER:=0; piece VARCHAR2(16000);
BEGIN
    IF value IS NULL THEN RAISE_APPLICATION_ERROR(-20071,'Native record text is missing'); END IF;
    WHILE offset_value<=DBMS_LOB.GETLENGTH(value) LOOP
        piece:=DBMS_LOB.SUBSTR(value,2000,offset_value);
        chars:=chars+LENGTH4(piece);
        IF chars>maximum_chars THEN RAISE_APPLICATION_ERROR(-20071,'Native record text exceeds its bound'); END IF;
        offset_value:=offset_value+LENGTH2(piece);
    END LOOP;
    IF chars<minimum_chars THEN RAISE_APPLICATION_ERROR(-20071,'Native record text is too short'); END IF;
END;
"""


def _text_guard(field):
    value, schema = ":NEW." + identifier(field.column), field.schema
    maximum = schema.get("maxLength")
    if maximum is None:
        maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
    body = f"require_text({value},{schema.get('minLength', 0)},{maximum});"
    if "enum" in schema:
        body += _deny(
            " AND ".join(f"DBMS_LOB.COMPARE({value},{literal(v)})<>0" for v in schema["enum"])
        )
    if "const" in schema:
        body += _deny(f"DBMS_LOB.COMPARE({value},{literal(schema['const'])})<>0")
    if schema.get("unpadded"):
        # Compare bytes, independent of the session's linguistic collation.
        whitespace = ",".join(
            "HEXTORAW('" + char.encode("utf-8").hex() + "')" for char in UNPADDED_WHITESPACE
        )
        for pos in ("1", f"DBMS_LOB.GETLENGTH({value})"):
            body += _deny(
                f"DBMS_LOB.GETLENGTH({value})>0 AND "
                f"UTL_I18N.STRING_TO_RAW(DBMS_LOB.SUBSTR({value},1,{pos}),'AL32UTF8') IN ({whitespace})"
            )
    if field.presence_column:
        present = ":NEW." + identifier(field.presence_column)
        body = (
            f"IF {present}=0 THEN " + _deny(f"{value} IS NOT NULL") + " ELSE " + body + " END IF;"
        )
    return body


def _scalar(table, field, *, reference):
    schema, col = field.schema, identifier(field.column)
    kind = schema["type"]
    if kind == "string":
        table.column(field.column, "VARCHAR2(512 CHAR)" if reference else "CLOB")
        return _text_guard(field)
    native = "NUMBER(19)" if kind == "integer" else "NUMBER(1)"
    table.column(field.column, native)
    if kind == "null":
        check = col + " IS NULL"
    else:
        check = col + " IS NOT NULL AND "
        check += (
            f"{col} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
            if kind == "integer"
            else f"{col} IN (0,1)"
        )
        if "const" in schema:
            check += f" AND {col}={int(schema['const'])}"
    if field.presence_column:
        present = identifier(field.presence_column)
        check = f"({present}=0 AND {col} IS NULL) OR ({present}=1 AND ({check}))"
    # Oracle reports columns participating in CHECKs in lexical name order.
    columns = sorted((field.column, *((field.presence_column,) if field.presence_column else ())))
    table.constraint("C", columns, condition=check)
    return ""


def _guard(table, body):
    name = table + "_G"
    body = (
        "DECLARE valid NUMBER;"
        + _TEXT_PROCEDURE
        + " BEGIN "
        + _deny("NOT INSERTING", "Native record versions are immutable")
        + body
        + " END;"
    )
    return NativeRecordObject(
        name.upper(),
        "trigger",
        f"CREATE TRIGGER {identifier(name)} BEFORE INSERT OR UPDATE OR DELETE ON {identifier(table)} "
        "FOR EACH ROW " + body,
        table.upper(),
        body=body,
    )


def record_schema_objects(layout, *, declarations):
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if layout not in declarations or any(
        item.plugin_id != layout.plugin_id for item in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    identity = layout.root.name + "_id"
    stable = _Table(identity)
    stable.column("record_id", "VARCHAR2(512 CHAR)", required=True)
    stable.constraint("P", ("record_id",))
    stable.constraint(
        "R", ("record_id",), target="resource_ownerships", target_columns=("resource_id",)
    )
    objects = [
        stable.finish(),
        _guard(
            identity,
            _exists(
                "branes WHERE id=:NEW.record_id AND DBMS_LOB.COMPARE(TO_CLOB(brane_type),"
                + literal(layout.declaration.stable_brane_type)
                + ")=0"
            ),
        ),
    ]
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        built, guard = _Table(table.name), ""
        for key in table.keys:
            built.column(
                key, "VARCHAR2(512 CHAR)" if key == "version_id" else "NUMBER(19)", required=True
            )
            if key != "version_id":
                built.constraint("C", (key,), condition=f"{identifier(key)}>=0")
        built.constraint("P", table.keys)
        if table is layout.root:
            for col, native in (
                ("record_id", "VARCHAR2(512 CHAR)"),
                ("revision", "NUMBER(19)"),
                ("content_object_id", "VARCHAR2(64 BYTE)"),
                ("lifecycle_event_id", "VARCHAR2(512 CHAR)"),
            ):
                built.column(col, native, required=True)
            built.constraint(
                "C", ("revision",), condition=f'"REVISION" BETWEEN 1 AND {SIGNED_64_MAX}'
            )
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
                "branes WHERE id=:NEW.version_id AND DBMS_LOB.COMPARE(TO_CLOB(brane_type),"
                + literal(layout.declaration.version_brane_type)
                + ")=0"
            )
        else:
            parent = tables[table.parent]
            built.constraint("R", parent.keys, target=parent.name, target_columns=parent.keys)
            extra = None
            if parent.kind == "array":
                extra = f":NEW.{identifier(table.keys[-1])}<p.item_count"
            else:
                field = next(field for field in parent.fields if field.child is table)
                if field.presence_column:
                    extra = f"p.{identifier(field.presence_column)}=1"
            if extra:
                match = " AND ".join(
                    f"p.{identifier(key)}=:NEW.{identifier(key)}" for key in parent.keys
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
                ":NEW.record_id"
                if table is layout.root
                else f"(SELECT record_id FROM {identifier(layout.root.name)} WHERE version_id=:NEW.version_id)"
            )
            value = ":NEW." + identifier(ref.column)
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
            built.column("item_count", "NUMBER(19)", required=True)
            built.constraint(
                "C",
                ("item_count",),
                condition=f'"ITEM_COUNT" BETWEEN {table.schema.get("minItems", 0)} AND {table.schema["maxItems"]}',
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    built.column(field.presence_column, "NUMBER(1)", required=True)
                    built.constraint(
                        "C",
                        (field.presence_column,),
                        condition=f"{identifier(field.presence_column)} IN (0,1)",
                    )
                if field.child is None:
                    reference = any(
                        ref.table == table.name and ref.column == field.column
                        for ref in layout.references
                    )
                    guard += _scalar(built, field, reference=reference)
        objects.extend((built.finish(), _guard(table.name, guard)))
    return tuple(objects)


def schema_plan(request):
    return build_schema_plan(request, record_schema_objects)


def clob_columns(table, layout):
    references = {ref.column for ref in layout.references} if table is layout.root else set()
    return tuple(
        field.column
        for field in table.fields
        if field.child is None
        and field.schema["type"] == "string"
        and field.column not in references
    )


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
