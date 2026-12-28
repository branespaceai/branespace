"""PostgreSQL/MySQL composite identity decoding against real canonical SQLite facts.

This verifies portable proof/overflow behavior, not native SQL execution plans.
"""

import copy
import importlib
import importlib.util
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
