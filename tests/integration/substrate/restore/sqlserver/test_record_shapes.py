"""Native record DDL probes; the minimal graph fixture is not full provider qualification."""

import unittest
from collections import Counter
from dataclasses import replace
from uuid import UUID

from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
from branespace.data_layer.common.domain_record_fields.rows import (
    content_identity,
    decompose_record,
)
from branespace.data_layer.sqlserver.extensions.record_schema import (
    identifier,
    literal,
    qualified,
    record_schema_objects,
)
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


def _uuid(value):
    return str(UUID(int=value, version=4))


def _value(value):
    if value is None:
        return "NULL"
    return literal(value) if isinstance(value, str) else str(int(value))


def _insert(table, values):
    return (
        "INSERT INTO "
        + qualified(table)
        + " ("
        + ",".join(map(identifier, values))
        + ") VALUES ("
        + ",".join(map(_value, values.values()))
        + ")"
    )


def probe_plan():
    """The same generated SQL cases can run over ODBC or a native Windows client."""
    declaration = record_declaration(reference=True)
    schema = dict(declaration.record_schema)
    schema["properties"] = dict(schema["properties"]) | {
        "choice": {"type": "string", "enum": ["x", "x ", "\x00😀", "z\x00"]},
        "trimmed": {"type": "string", "maxLength": 8, "unpadded": True},
        "fixed": {"type": "string", "const": "x'); DROP TABLE branes; --\x00😀"},
    }
    layout = compile_record_layout(PLUGIN, replace(declaration, record_schema=schema))
    target = compile_record_layout(PLUGIN, record_declaration("target"))
    layouts = (layout, target)
    tables = {table.name: table for table in layout.tables}
    fields = {field.name: field for field in layout.root.fields}
    text = "NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8"
    setup = [
        f"CREATE TABLE [__core__].[branes] (id {text} PRIMARY KEY NONCLUSTERED,brane_type {text} NOT NULL)",
        f"CREATE TABLE [__core__].[resource_ownerships] (resource_id {text} PRIMARY KEY NONCLUSTERED "
        f"REFERENCES [__core__].[branes](id),principal_id {text} NOT NULL,private_space_id {text} NOT NULL)",
        f"CREATE TABLE [__core__].[events] (id {text} PRIMARY KEY NONCLUSTERED)",
        f"CREATE TABLE [__core__].[structured_content_references] (brane_id {text},"
        "object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8,PRIMARY KEY NONCLUSTERED(brane_id,object_id),"
        "FOREIGN KEY(brane_id) REFERENCES [__core__].[branes](id))",
        "CREATE TABLE [__core__].[sqlserver_storage_changes] (singleton int PRIMARY KEY,revision bigint NOT NULL)",
        "INSERT INTO [__core__].[sqlserver_storage_changes] VALUES(1,0)",
    ]
    objects = [obj for item in layouts for obj in record_schema_objects(item, declarations=layouts)]
    setup += [obj.sql for obj in objects if obj.kind == "table" and obj.name.endswith("_id")]
    setup += [obj.sql for obj in objects if not (obj.kind == "table" and obj.name.endswith("_id"))]
    for value, principal in ((1, "p"), (2, "other")):
        setup += [
            _insert(
                "branes", {"id": _uuid(value), "brane_type": target.declaration.stable_brane_type}
            ),
            _insert(
                "resource_ownerships",
                {"resource_id": _uuid(value), "principal_id": principal, "private_space_id": "s"},
            ),
            _insert(target.root.name + "_id", {"record_id": _uuid(value)}),
        ]
    setup += [_insert("events", {"id": _uuid(3)})]
    cases = []

    def add(
        name,
        document=None,
        *,
        overrides=None,
        extra=(),
        error=None,
        stable_type=None,
        version_type=None,
        alter_rows=None,
    ):
        doc = document if document is not None else sample_document() | {"target": _uuid(1)}
        record, version, content = _uuid(10), _uuid(11), content_identity(layout, doc)
        statements = [
            _insert(
                "branes",
                {"id": record, "brane_type": stable_type or layout.declaration.stable_brane_type},
            ),
            _insert(
                "branes",
                {
                    "id": version,
                    "brane_type": version_type or layout.declaration.version_brane_type,
                },
            ),
            _insert(
                "resource_ownerships",
                {"resource_id": record, "principal_id": "p", "private_space_id": "s"},
            ),
            _insert("structured_content_references", {"brane_id": version, "object_id": content}),
            _insert(layout.root.name + "_id", {"record_id": record}),
        ]
        native_rows = []
        for item in decompose_record(layout, doc).rows:
            table = tables[item.table]
            values = dict(
                zip(
                    (*table.keys, *table.value_columns),
                    (version, *item.positions, *item.values),
                    strict=True,
                )
            )
            if table is layout.root:
                values.update(
                    record_id=record,
                    revision=1,
                    content_object_id=content,
                    lifecycle_event_id=_uuid(3),
                )
                values.update(overrides or {})
            native_rows.append((table.name, values))
        if alter_rows:
            native_rows = alter_rows(native_rows)
        statements += [_insert(table, values) for table, values in native_rows]
        statements += list(extra)
        assertions = []
        if error is None:
            for table, values in native_rows:
                predicate = " AND ".join(
                    identifier(key) + " IS NULL"
                    if value is None
                    else "DATALENGTH("
                    + identifier(key)
                    + ")="
                    + str(len(value.encode("utf-16le")))
                    + " AND CONVERT(varbinary(max),"
                    + identifier(key)
                    + ")=CONVERT(varbinary(max),"
                    + literal(value)
                    + ")"
                    if isinstance(value, str)
                    else identifier(key) + "=" + _value(value)
                    for key, value in values.items()
                )
                assertions.append(
                    "SELECT COUNT(*) AS value FROM " + qualified(table) + " WHERE " + predicate
                )
            counts = Counter(table for table, _ in native_rows)
            assertions += [
                f"SELECT CASE WHEN COUNT(*)={counts[table]} THEN 1 ELSE 0 END AS value FROM {qualified(table)}"
                for table in tables
            ]
        cases.append(
            {"name": name, "statements": statements, "assertions": assertions, "error": error}
        )

    add("exact_nested_unicode_and_int64")
    add(
        "absent_empty_and_null",
        {"label": "Empty", "nothing": None, "text": "", "tags": [], "detail": {}},
    )
    add("unicode_limit_counts_characters", {"label": "Unicode", "text": "😀" * 8})
    add("trailing_spaces_are_preserved", {"label": "Spaces", "text": "x "})
    add("enum_terminal_nul", {"label": "Exact", "choice": "z\x00"})
    add(
        "enum_nul_and_literal_sql",
        {"label": "Exact", "choice": "\x00😀", "fixed": schema["properties"]["fixed"]["const"]},
    )
    for name, field, value in (
        ("unicode_too_long", "text", "😀" * 9),
        ("required_null", "label", None),
        ("boolean_not_boolean", "enabled", 2),
        ("null_slot_not_null", "nothing", 1),
        ("negative_count", "count", -1),
    ):
        add(name, overrides={fields[field].column: value}, error=547)
    add(
        "absent_value_is_not_null",
        {"label": "Absent"},
        overrides={fields["text"].column: "unexpected"},
        error=547,
    )
    add(
        "present_value_is_null",
        {"label": "Present"},
        overrides={fields["text"].presence_column: 1},
        error=547,
    )
    add(
        "enum_does_not_ignore_extra_space",
        {"label": "Enum", "choice": "x"},
        overrides={fields["choice"].column: "x  "},
        error=547,
    )
    add(
        "enum_rejects_trailing_nul",
        {"label": "Enum", "choice": "x"},
        overrides={fields["choice"].column: "x\x00"},
        error=547,
    )
    add(
        "enum_rejects_truncated_nul",
        {"label": "Enum", "choice": "z\x00"},
        overrides={fields["choice"].column: "z"},
        error=547,
    )
    add(
        "const_is_exact",
        {"label": "Const", "fixed": schema["properties"]["fixed"]["const"]},
        overrides={fields["fixed"].column: "x"},
        error=547,
    )
    add(
        "unpadded_rejects_whitespace",
        {"label": "Trim", "trimmed": "x"},
        overrides={fields["trimmed"].column: "x\u00a0"},
        error=547,
    )
    add("reference_requires_target", overrides={fields["target"].column: _uuid(99)}, error=547)
    add("reference_requires_same_owner", overrides={fields["target"].column: _uuid(2)}, error=50071)
    add("stable_type_is_exact", stable_type="fixture.other", error=50071)
    add("version_type_is_exact", version_type="fixture.other.version", error=50071)
    add(
        "stable_type_rejects_trailing_nul",
        stable_type=layout.declaration.stable_brane_type + "\x00",
        error=50071,
    )
    add(
        "version_type_rejects_trailing_nul",
        version_type=layout.declaration.version_brane_type + "\x00",
        error=50071,
    )

    def bad_position(native):
        index = next(i for i, (table, _) in enumerate(native) if tables[table].keys[-1] == "i0")
        table, values = native[index]
        return native[:index] + [(table, values | {"i0": 99})] + native[index + 1 :]

    add("child_position_matches_parent_count", alter_rows=bad_position, error=50071)
    add(
        "child_presence_matches_parent",
        overrides={fields["detail"].presence_column: 0},
        error=50071,
    )
    for action in ("UPDATE", "DELETE"):
        statement = (
            "UPDATE "
            + qualified(layout.root.name)
            + " SET "
            + identifier(fields["label"].column)
            + "="
            + literal("Changed")
            if action == "UPDATE"
            else "DELETE FROM " + qualified(layout.root.name)
        )
        add("immutable_" + action.lower(), {"label": "Original"}, extra=(statement,), error=50071)
    valid, invalid = _uuid(20), _uuid(21)
    cases.append(
        {
            "name": "multirow_trigger_checks_every_identity",
            "error": 50071,
            "assertions": [],
            "statements": [
                _insert(
                    "branes", {"id": valid, "brane_type": layout.declaration.stable_brane_type}
                ),
                _insert("branes", {"id": invalid, "brane_type": "fixture.other"}),
                *[
                    _insert(
                        "resource_ownerships",
                        {"resource_id": key, "principal_id": "p", "private_space_id": "s"},
                    )
                    for key in (valid, invalid)
                ],
                "INSERT INTO "
                + qualified(layout.root.name + "_id")
                + "(record_id) VALUES("
                + literal(valid)
                + "),("
                + literal(invalid)
                + ")",
            ],
        }
    )
    return {
        "setup": setup,
        "cases": cases,
        "native_tables": [obj.name for obj in objects if obj.kind == "table"],
    }


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerNativeRecordShapeTests(unittest.TestCase):
    def test_compiled_shapes_enforce_native_values_references_and_immutable_versions(self):
        import pyodbc

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import (
            execute,
            native_error_number,
            row,
        )
        from tests.support.substrate.sqlserver import initialize_fixture

        fixture = initialize_fixture(self, initialize=False)
        plan = probe_plan()
        with open_connection(fixture.owner, namespace_required=False) as connection:
            execute(connection, "BEGIN TRANSACTION")
            try:
                for statement in plan["setup"]:
                    execute(connection, statement)
                for case in plan["cases"]:
                    with self.subTest(case=case["name"]):
                        execute(connection, "SAVE TRANSACTION record_case")
                        try:
                            if case["error"] is None:
                                for statement in case["statements"]:
                                    execute(connection, statement)
                                for statement in case["assertions"]:
                                    self.assertEqual(row(connection, statement)["value"], 1)
                            else:
                                with self.assertRaises(pyodbc.Error) as failure:
                                    for statement in case["statements"]:
                                        execute(connection, statement)
                                self.assertEqual(
                                    native_error_number(failure.exception), case["error"]
                                )
                        finally:
                            execute(connection, "ROLLBACK TRANSACTION record_case")
            finally:
                execute(connection, "ROLLBACK TRANSACTION")
