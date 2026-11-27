"""Native PostgreSQL record shapes; inert generation, no database effects.

Text uses a reversible two-escape scalar representation because PostgreSQL text
cannot contain U+0000. Ordinary text is unchanged except backslashes; references
are canonical UUIDs and therefore retain their native text foreign keys.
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


def identifier(name):
    if type(name) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name) is None:
        raise RecordLayoutUnsupported("Invalid generated native record identifier.")
    return '"' + name + '"'


def literal(value):
    return "convert_from(decode('" + value.encode("utf-8").hex() + "','hex'),'UTF8')"


def encode_text(value):
    return value.replace("\\", "\\\\").replace("\x00", "\\0")


def decode_text(value):
    if type(value) is not str:
        raise RecordLayoutUnsupported("Native record text has an invalid type.")
    decoded, index = [], 0
    while index < len(value):
        char = value[index]
        index += 1
        if char == "\\":
            if index == len(value) or value[index] not in ("\\", "0"):
                raise RecordLayoutUnsupported("Native record text escape is invalid.")
            char = "\x00" if value[index] == "0" else "\\"
            index += 1
        decoded.append(char)
    return "".join(decoded)


def text_columns(table):
    return {
        field.column
        for field in table.fields
        if field.child is None and field.schema["type"] == "string"
    }


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str


def _scalar(field):
    schema, col = field.schema, identifier(field.column)
    kind = schema["type"]
    if kind == "null":
        return 'TEXT COLLATE "C"', col + " IS NULL"
    parts = [col + " IS NOT NULL"]
    if kind == "string":
        # Each valid escape is one logical character. Reject a leftover lone
        # backslash independently; no database function has to construct NUL.
        pattern = literal(r"\\[\\0]")
        shortened = f"regexp_replace({col},{pattern},'x','g')"
        maximum = schema.get("maxLength")
        if maximum is None:
            maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
        parts += [
            f"position({literal(chr(92))} in {shortened})=0",
            f"char_length({shortened}) BETWEEN {schema.get('minLength', 0)} AND {maximum}",
        ]
        if "enum" in schema:
            parts.append(f"{col} IN ({','.join(literal(encode_text(v)) for v in schema['enum'])})")
        if schema.get("unpadded"):
            parts.append(f"{col}=btrim({col},{literal(UNPADDED_WHITESPACE)})")
        native = 'TEXT COLLATE "C"'
    elif kind == "integer":
        parts.append(
            f"{col} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
        )
        native = "BIGINT"
    else:
        parts.append(f"{col} IN (0,1)")
        native = "SMALLINT"
    if "const" in schema:
        value = (
            literal(encode_text(schema["const"])) if kind == "string" else str(int(schema["const"]))
        )
        parts.append(f"{col}={value}")
    return native, " AND ".join(parts)


def _trigger(name, table, actions, body):
    function = name + "f"
    return (
        NativeRecordObject(
            function,
            "function",
            f"CREATE FUNCTION {identifier(function)}() RETURNS trigger "
            "LANGUAGE plpgsql AS $record_guard$ BEGIN " + body + " RETURN NEW; END; $record_guard$",
        ),
        NativeRecordObject(
            name,
            "trigger",
            f"CREATE TRIGGER {identifier(name)} BEFORE {actions} "
            f"ON {identifier(table)} FOR EACH ROW EXECUTE FUNCTION {identifier(function)}()",
        ),
    )


def _deny(condition, message):
    return f"IF {condition} THEN RAISE EXCEPTION '{message}' USING ERRCODE='23514'; END IF;"


def record_schema_objects(layout, *, declarations):
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if layout not in declarations or any(
        item.plugin_id != layout.plugin_id for item in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    identity_name = layout.root.name + "_id"
    objects = [
        NativeRecordObject(
            identity_name,
            "table",
            f'CREATE TABLE {identifier(identity_name)} (record_id TEXT COLLATE "C" PRIMARY KEY '
            "REFERENCES resource_ownerships(resource_id))",
        )
    ]
    objects.extend(
        _trigger(
            identity_name + "_g",
            identity_name,
            "INSERT",
            _deny(
                "NOT EXISTS (SELECT 1 FROM branes WHERE id=NEW.record_id AND brane_type="
                + literal(layout.declaration.stable_brane_type)
                + ")",
                "Native record type mismatch",
            ),
        )
    )
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        columns = [
            f"{identifier(key)} "
            + ('TEXT COLLATE "C"' if key == "version_id" else "BIGINT")
            + " NOT NULL"
            + ("" if key == "version_id" else f" CHECK ({identifier(key)}>=0)")
            for key in table.keys
        ]
        constraints = [f"PRIMARY KEY ({','.join(map(identifier, table.keys))})"]
        if table is layout.root:
            columns += [
                'record_id TEXT COLLATE "C" NOT NULL',
                "revision BIGINT NOT NULL CHECK (revision>0)",
                'content_object_id TEXT COLLATE "C" NOT NULL',
                'lifecycle_event_id TEXT COLLATE "C" NOT NULL',
            ]
            constraints += [
                "UNIQUE (record_id,revision)",
                f"FOREIGN KEY(record_id) REFERENCES {identifier(identity_name)}(record_id)",
                "FOREIGN KEY(version_id) REFERENCES branes(id)",
                "FOREIGN KEY(version_id,content_object_id) "
                "REFERENCES structured_content_references(brane_id,object_id)",
                "FOREIGN KEY(lifecycle_event_id) REFERENCES events(id)",
            ]
        else:
            keys = ",".join(map(identifier, tables[table.parent].keys))
            constraints.append(f"FOREIGN KEY({keys}) REFERENCES {identifier(table.parent)}({keys})")
        for ref in layout.references:
            if ref.table != table.name:
                continue
            target = by_type[ref.target_record_type_id].root.name
            columns_to_target = [identifier(ref.column)]
            target_columns = "record_id"
            if ref.revision_column is None:
                target += "_id"
            else:
                columns_to_target.append(identifier(ref.revision_column))
                target_columns += ",revision"
            constraints.append(
                f"FOREIGN KEY({','.join(columns_to_target)}) REFERENCES {identifier(target)}({target_columns})"
            )
        if table.kind == "array":
            columns.append(
                f"item_count BIGINT NOT NULL CHECK (item_count BETWEEN "
                f"{table.schema.get('minItems', 0)} AND {table.schema['maxItems']})"
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    present = identifier(field.presence_column)
                    columns.append(f"{present} SMALLINT NOT NULL CHECK ({present} IN (0,1))")
                if field.child is None:
                    native, check = _scalar(field)
                    columns.append(f"{identifier(field.column)} {native}")
                    if field.presence_column:
                        check = f"({present}=0 AND {identifier(field.column)} IS NULL) OR ({present}=1 AND ({check}))"
                    constraints.append(f"CHECK ({check})")
        objects.append(
            NativeRecordObject(
                table.name,
                "table",
                f"CREATE TABLE {identifier(table.name)} ({','.join(columns + constraints)})",
            )
        )
    checks = [
        "NOT EXISTS (SELECT 1 FROM branes WHERE id=NEW.version_id "
        f"AND brane_type={literal(layout.declaration.version_brane_type)})"
    ]
    for ref in layout.references:
        if ref.table != layout.root.name:
            continue
        value = "NEW." + identifier(ref.column)
        checks.append(
            f"({value} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM resource_ownerships source "
            "JOIN resource_ownerships target ON target.principal_id=source.principal_id "
            "AND target.private_space_id=source.private_space_id "
            f"WHERE source.resource_id=NEW.record_id AND target.resource_id={value}))"
        )
    objects.extend(
        _trigger(
            layout.root.name + "_g",
            layout.root.name,
            "INSERT",
            _deny(" OR ".join(checks), "Native record reference mismatch"),
        )
    )
    for name in (identity_name, *tables):
        objects.extend(
            _trigger(
                name + "_m",
                name,
                "UPDATE OR DELETE",
                _deny("true", "Native record versions are immutable"),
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
        if extra:
            match = " AND ".join(
                f"p.{identifier(key)}=NEW.{identifier(key)}" for key in parent.keys
            )
            objects.extend(
                _trigger(
                    table.name + "_g",
                    table.name,
                    "INSERT",
                    _deny(
                        f"NOT EXISTS (SELECT 1 FROM {identifier(parent.name)} p WHERE {match} AND {extra})",
                        "Native record child membership differs",
                    ),
                )
            )
    for table in layout.tables:
        if table is layout.root:
            continue
        checks = []
        for ref in layout.references:
            if ref.table == table.name:
                checks.append(
                    "NOT EXISTS (SELECT 1 FROM resource_ownerships source "
                    "JOIN resource_ownerships target ON target.principal_id=source.principal_id "
                    "AND target.private_space_id=source.private_space_id "
                    f"JOIN {identifier(layout.root.name)} parent ON parent.record_id=source.resource_id "
                    f"WHERE parent.version_id=NEW.version_id AND target.resource_id=NEW.{identifier(ref.column)})"
                )
        if checks:
            objects.extend(
                _trigger(
                    table.name + "_r",
                    table.name,
                    "INSERT",
                    _deny(" OR ".join(checks), "Native record reference owner differs"),
                )
            )
    from branespace.data_layer.postgresql.transactions.change_tracking import (
        TRIGGER_NAME,
        trigger_sql,
    )

    # PostgreSQL trigger names are local to a table. The object manifest needs
    # globally unique names, so generated record tables use a table-derived one.
    for name in (identity_name, *tables):
        clock_name = name + "_c"
        clock_sql = (
            trigger_sql(name)
            .as_string()
            .replace('"' + TRIGGER_NAME + '"', identifier(clock_name), 1)
        )
        objects.append(NativeRecordObject(clock_name, "trigger", clock_sql))
    return tuple(objects)


def schema_plan(request):
    return build_schema_plan(request, record_schema_objects)
