"""Native SQL Server JSON extraction preserves typed, nested and unbounded values."""

import json
from uuid import uuid4

from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SQLServerJSONKeyTests(SQLServerRestoreFixture):
    def test_nested_identity_path_does_not_match_a_literal_dotted_key_or_wrong_type(self):
        from branespace.data_layer.sqlserver.database.event_queries import (
            identity_key,
            identity_match,
        )
        from branespace.data_layer.sqlserver.database.statements import rows

        identifier = str(uuid4())
        with self.provider().session() as session, session.transaction():
            expected = session.events.append(
                event_type="test.native.identity",
                source="test",
                actor_id=None,
                payload={"preparation": {"binding": {"operation_id": identifier}}},
            )
            for value in (
                {"preparation.binding.operation_id": identifier},
                {"preparation": {"binding": {"operation_id": 12}}},
                {"preparation": {"binding": {"operation_id": identifier + " "}}},
            ):
                session.events.append(
                    event_type="test.native.identity", source="test", actor_id=None, payload=value
                )
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            found = rows(
                session._connection,
                "SELECT id FROM events WHERE event_type='test.native.identity' AND "
                + identity_match("preparation.binding.operation_id", "identity"),
                {"identity": identifier},
            )
            self.assertEqual(found, ({"id": expected.id},))
            keys = rows(
                session._connection,
                "SELECT "
                + identity_key("preparation.binding.operation_id")
                + " AS value FROM events WHERE event_type='test.native.identity' ORDER BY sequence",
            )
            self.assertEqual(keys, tuple({"value": v} for v in (identifier, None, None, None)))

    def test_json_values_distinguish_null_boolean_number_string_and_long_unicode(self):
        from branespace.data_layer.sqlserver.database.statements import row

        value = "🧠" + "a" * 5000 + " "
        document = json.dumps({"value": value, "boolean": True, "number": 4, "null": None})
        with self.provider().session(readonly=True) as session:
            for key, kind, expected in (
                ("value", 1, json.dumps(value, ensure_ascii=False)),
                ("boolean", 3, "true"),
                ("number", 2, "4"),
                ("null", 0, "null"),
                ("missing", None, None),
            ):
                with self.subTest(key=key):
                    result = row(
                        session._connection,
                        "SELECT [__core__].core_json_type(%(doc)s,'$',%(key)s) AS kind, "
                        "[__core__].core_json_fragment(%(doc)s,'$',%(key)s) AS value",
                        {"doc": document, "key": key},
                    )
                    self.assertEqual(result, {"kind": kind, "value": expected})
            for left, right, equal in (
                ('{"x":[1,null,true]}', '{"x":[1.0,null,true]}', True),
                ('{"b":2,"a":1}', '{"a":1,"b":2}', True),
                ('"value "', '"value"', False),
                ("true", "1", False),
                ('{"a":1,"a":1}', '{"a":1}', False),
                ("100e-2", "1", True),
            ):
                with self.subTest(left=left, right=right):
                    result = row(
                        session._connection,
                        "SELECT [__core__].core_json_equal(%(left)s,%(right)s) AS value",
                        {"left": left, "right": right},
                    )
                    self.assertEqual(result, {"value": equal})
