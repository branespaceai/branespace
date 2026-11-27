"""PostgreSQL/MySQL composite identity decoding against real canonical SQLite facts.

This verifies portable proof/overflow behavior, not native SQL execution plans.
"""

import copy
import importlib
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    LocalIdentityUnavailable,
)


class ClosedCursorRecordsTests(unittest.TestCase):
    def test_owner_cannot_replace_the_closed_acquisition_bound(self):
        from branespace.data_layer.common.transactions.query_parts import statement

        part = (
            ["fixture AS (SELECT 1 AS id FROM dual)"],
            ["SELECT 'fixture' AS record_role,'1' AS record_key,0 AS record_position FROM fixture"],
            ["v.id AS value"],
            ["LEFT JOIN fixture v ON 1=1"],
            {"closed_maximum_rows": 1000},
        )
        with self.assertRaisesRegex(ValueError, "collides"):
            statement((part,), dialect="oracle", maximum_rows=1)

    def test_wide_rows_preserve_values_for_sequence_and_mapping_drivers(self):
        from branespace.data_layer.common.transactions.query_parts import cursor_records

        names = tuple(f"field_{index}" for index in range(256))
        values = (None, "unicode \u03bb", 7, 1.5, b"binary") * 51 + ("last",)
        sql = "SELECT " + ",".join(f"? AS {name}" for name in names)
        expected = dict(zip(names, values, strict=True))

        def mapping(cursor, row):
            return dict(zip((column[0] for column in cursor.description), row, strict=True))

        for factory in (None, sqlite3.Row, mapping):
            with self.subTest(factory=factory), closing(sqlite3.connect(":memory:")) as connection:
                connection.row_factory = factory
                with closing(connection.execute(sql, values)) as cursor:
                    self.assertEqual(cursor_records(cursor, 2), (expected,))

    def test_bounded_conversion_leaves_overflow_for_the_caller(self):
        from branespace.data_layer.common.transactions.query_parts import cursor_records

        with closing(sqlite3.connect(":memory:")) as connection:
            connection.row_factory = sqlite3.Row
            with closing(
                connection.execute("SELECT 1 AS ordinal UNION ALL SELECT 2 UNION ALL SELECT 3")
            ) as cursor:
                self.assertEqual(cursor_records(cursor, 2), ({"ordinal": 1}, {"ordinal": 2}))
                self.assertEqual(cursor_records(cursor, 2), ({"ordinal": 3},))

    def test_ambiguous_columns_are_rejected_instead_of_silently_overwritten(self):
        from branespace.data_layer.common.transactions.query_parts import cursor_records

        with (
            closing(sqlite3.connect(":memory:")) as connection,
            closing(connection.execute("SELECT 1 AS repeated, 2 AS repeated")) as cursor,
            self.assertRaisesRegex(ValueError, "ambiguous columns"),
        ):
            cursor_records(cursor, 1)


class NativeIdentityQueryPartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )
        from branespace.data_layer.sqlite.database.manager import connect_database
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
        from branespace.data_layer.sqlite.substrate.identity import current
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        path = Path(directory.name) / "identity.sqlite3"
        storage_identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        SQLiteCoreStorageBootstrap(path).initialize(storage_identity)
        owner = SQLiteConnectionOwner(path)
        cls.addClassCleanup(owner.close)
        provider = SQLiteConversationStorageProvider(
            path, expected_identity=storage_identity, connection_owner=owner
        )
        with provider.session() as session, session.transaction() as scope:
            cls.identity = initialize_local_identity_in_session(session, scope=scope)
        with closing(connect_database(path)) as connection:
            cls.raw = [
                dict(row)
                for row in connection.execute(
                    current._LOCAL,
                    {
                        "owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                        "identity_kind": LOCAL_IDENTITY_EVENT_TYPE,
                    },
                ).fetchall()
            ]

    def modules(self):
        found = False
        for engine, driver in (("postgresql", "psycopg"), ("mysql", "pymysql")):
            if importlib.util.find_spec(driver) is not None:
                found = True
                yield importlib.import_module(
                    f"branespace.data_layer.{engine}.governance.identity.current"
                )
        if not found:
            self.skipTest("requires one optional native driver")

    def records(self):
        return [
            {
                "record_role": "identity_" + row["record_role"],
                "record_key": "1",
                "record_position": position,
                **{"identity_" + key: value for key, value in row.items() if key != "record_role"},
            }
            for position, row in enumerate(self.raw, 1)
        ]

    def test_full_canonical_graph_decodes_independently_of_returned_row_order(self):
        for module in self.modules():
            with self.subTest(engine=module.__name__):
                self.assertEqual(
                    module.decode_current_identity_records(self.records()), self.identity
                )
                self.assertEqual(
                    module.decode_current_identity_records(list(reversed(self.records()))),
                    self.identity,
                )
                self.assertEqual(
                    module._decode_local_groups(module._group_records(self.raw)), self.identity
                )

    def test_empty_evidence_is_absent_but_partial_evidence_is_not(self):
        for module in self.modules():
            with self.subTest(engine=module.__name__):
                self.assertIsNone(module.decode_current_identity_records([]))
                rows = [
                    row
                    for row in self.records()
                    if row["record_role"] not in {"identity_binding", "identity_local_event"}
                ]
                for position, row in enumerate(rows, 1):
                    row["record_position"] = position
                with self.assertRaises(LocalIdentityUnavailable):
                    module.decode_current_identity_records(rows)

    def test_duplicate_canonical_witnesses_survive_envelope_numbering_and_are_rejected(self):
        for module in self.modules():
            for role in module._ROLES:
                with self.subTest(engine=module.__name__, role=role):
                    rows = self.records()
                    duplicate = copy.deepcopy(
                        next(row for row in rows if row["record_role"] == "identity_" + role)
                    )
                    duplicate["record_position"] = len(rows) + 1
                    with self.assertRaises(LocalIdentityUnavailable):
                        module.decode_current_identity_records([*rows, duplicate])

    def test_missing_witnesses_and_corrupt_graph_fields_remain_failures(self):
        changes = (
            ("binding", "identity_b_local_binding", "foreign"),
            ("local_event", "identity_e_payload_json", "{}"),
            ("principal", "identity_n_brane_type", "foreign"),
            ("space_event", "identity_e_source", "foreign"),
            ("owner", "identity_r_source_event_id", str(uuid4())),
            ("owner_event", "identity_e_sequence", 1),
            ("participant", "identity_p_target_id", str(uuid4())),
        )
        for module in self.modules():
            for role, column, value in changes:
                with self.subTest(engine=module.__name__, role=role):
                    rows = self.records()
                    next(row for row in rows if row["record_role"] == "identity_" + role)[
                        column
                    ] = value
                    with self.assertRaises(LocalIdentityUnavailable):
                        module.decode_current_identity_records(rows)
            for role in module._ROLES:
                rows = [row for row in self.records() if row["record_role"] != "identity_" + role]
                for position, row in enumerate(rows, 1):
                    row["record_position"] = position
                with (
                    self.subTest(engine=module.__name__, missing=role),
                    self.assertRaises(LocalIdentityUnavailable),
                ):
                    module.decode_current_identity_records(rows)

    def test_envelope_ambiguity_gaps_and_overflow_are_rejected(self):
        cases = []
        for column, value in (
            ("record_role", "identity_unknown"),
            ("record_key", "2"),
            ("record_position", True),
            ("record_position", 0),
            ("record_position", 100),
        ):
            rows = self.records()
            rows[0][column] = value
            cases.append(rows)
        rows = self.records()
        rows[1]["record_position"] = rows[0]["record_position"]
        cases.extend((rows, self.records() * 2))
        rows = self.records()
        del rows[0]["identity_b_source_event_id"]
        cases.append(rows)
        for module in self.modules():
            for case, rows in enumerate(cases):
                with (
                    self.subTest(engine=module.__name__, case=case),
                    self.assertRaises(LocalIdentityUnavailable),
                ):
                    module.decode_current_identity_records(rows)

    def test_composition_names_are_disjoint_and_duplicate_evidence_keys_remain_distinct(self):
        for module in self.modules():
            with self.subTest(engine=module.__name__):
                ctes, keys, columns, joins, parameters = module.current_identity_query_parts()
                self.assertTrue(all(name.startswith("identity_") for name in parameters))
                self.assertTrue(all(" AS identity_" in column for column in columns))
                self.assertIn("UNION ALL", " ".join(ctes))
                self.assertIn("LIMIT 16", " ".join(ctes))
                self.assertIn("identity_ordinal AS record_position", " ".join(keys))
                self.assertIn("k.record_position=identity_rows.identity_ordinal", " ".join(joins))

    def test_private_scope_reuse_requires_exact_identity_connection_and_transactions(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.transactions.fact_readers import (
            local_identity_proves_private_scope,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        connection, transactions = object(), object()
        identity = SimpleNamespace(
            _connection=connection, _transactions=transactions, read=lambda: self.identity
        )
        owner = SimpleNamespace(
            _connection=connection, _transactions=transactions, _local_identity=identity
        )
        principal = PrincipalScope(self.identity.principal_id, self.identity.private_space_id)
        self.assertTrue(local_identity_proves_private_scope(owner, principal))
        foreign = PrincipalScope(str(uuid4()), str(uuid4()))
        self.assertFalse(local_identity_proves_private_scope(owner, foreign))
        for field in ("_connection", "_transactions"):
            original = getattr(identity, field)
            setattr(identity, field, object())
            with self.assertRaises(TransactionScopeError):
                local_identity_proves_private_scope(owner, principal)
            setattr(identity, field, original)

    def test_private_scope_reuse_preserves_unrelated_local_failure_and_guard_failures(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.data_layer.common.transactions.fact_readers import (
            local_identity_proves_private_scope,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        connection, transactions = object(), object()
        read = Mock()
        owner = SimpleNamespace(
            _connection=connection,
            _transactions=transactions,
            _local_identity=SimpleNamespace(
                _connection=connection, _transactions=transactions, read=read
            ),
        )
        principal = PrincipalScope(self.identity.principal_id, self.identity.private_space_id)
        read.return_value = None
        self.assertFalse(local_identity_proves_private_scope(owner, principal))
        read.side_effect = LocalIdentityUnavailable("fixture")
        self.assertFalse(local_identity_proves_private_scope(owner, principal))
        failure = TransactionScopeError("fixture")
        read.side_effect = failure
        with self.assertRaises(TransactionScopeError) as caught:
            local_identity_proves_private_scope(owner, principal)
        self.assertIs(caught.exception, failure)
