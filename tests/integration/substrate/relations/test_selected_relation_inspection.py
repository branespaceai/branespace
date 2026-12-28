"""Actual local relation inspection over selected SQLite and native PostgreSQL."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.substrate_inspection.relations.queries import list_relations
from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.ports.substrate.relations import RelationReadError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.substrate.restore.native import fixture
from tests.support.substrate.home import initialized_home

PRIVATE_MARKER = "private-relation-inspection-marker"


class _RelationCases:
    def create(self, *, target_type="plugin", target_id="Target", peers=None, relation_id=None):
        participants = [RelationParticipant("same", target_type, target_id, 1)]
        if peers is None:
            peers = (("policy", "second"), ("device", "third"))
        participants.extend(
            RelationParticipant("same", kind, value, index)
            for index, (kind, value) in enumerate(peers, start=2)
        )
        with (
            self.writer.session() as session,
            patch(
                "branespace.kernel.services.branes.service.new_id",
                return_value=relation_id if relation_id is not None else str(uuid4()),
            ),
        ):
            return BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            ).create_relation(
                relation_type="fixture.related",
                participants=tuple(participants),
                actor_id="local.node.operator",
                weight=0.5,
                schema_version=2,
            )

    def inspect(self, storage=None, **keywords):
        values = {"target_type": "plugin", "target_id": "Target", **keywords}
        return list_relations(
            home=self.absent_home,
            storage_provider=self.storage if storage is None else storage,
            **values,
        )

    def update(self, sql, parameters):
        with self.writer.session() as session, session.transaction():
            session._connection.execute(sql, parameters)

    def assert_unavailable(self, result):
        self.assertEqual(result.database_error, "relation registry could not be read.")
        self.assertEqual(result.relations, ())
        self.assertEqual(result.invalid_relations, ())
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_relation_count, 0)
        self.assertNotIn(PRIVATE_MARKER, repr(result))

    def test_nonfinite_weight_is_invalid_without_raw_attributes(self):
        relation = self.create()
        self.update(
            f"UPDATE relations SET weight={self.placeholder} WHERE id={self.placeholder}",
            (float("inf"), relation.id),
        )
        result = self.inspect()
        self.assertIsNone(result.database_error)
        self.assertEqual(result.relations, ())
        self.assertEqual(result.invalid_relation_count, 1)
        self.assertEqual(result.invalid_relations[0].error, "relation invalid")
        self.assertFalse(hasattr(result.invalid_relations[0], "weight"))
        self.assertFalse(hasattr(result.invalid_relations[0], "participants"))

    def test_invalid_bounds_and_selectors_rejected_before_open(self):
        unopened = Mock()
        invalid = (
            {"limit": True},
            {"limit": 0},
            {"limit": 101},
            {"limit": "1"},
            {"target_type": "unknown"},
            {"target_id": " padded"},
            {"target_id": ""},
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.inspect(unopened, **values)
        unopened.session.assert_not_called()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for limit in (True, 0, 101, "1"):
                with self.subTest(limit=limit), self.assertRaises(RelationReadError):
                    session.relations.read_results_for_target(
                        target_type="plugin", target_id="Target", limit=limit
                    )

    def test_participants_are_read_from_same_snapshot_as_relation_rows(self):
        relation = self.create()
        fired = False
        committed = False
        participant_reads = []

        def mutate():
            nonlocal committed
            if self.placeholder == "?":
                uri = self.writer.path.as_uri() + "?mode=rw"
                with closing(sqlite3.connect(uri, uri=True, timeout=0)) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        connection.execute(
                            "UPDATE relation_participants SET role=? WHERE relation_id=?",
                            ("changed", relation.id),
                        )
                        connection.execute("COMMIT")
                        committed = True
                    except sqlite3.OperationalError as exc:
                        self.assertEqual(exc.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                        connection.execute("ROLLBACK")
            else:
                with self.writer.session() as writer, writer.transaction():
                    writer._connection.execute(
                        "UPDATE relation_participants SET role=%s WHERE relation_id=%s",
                        ("changed", relation.id),
                    )
                committed = True

        if self.placeholder == "?":
            from branespace.data_layer.sqlite.substrate.relations import store
        else:
            from branespace.data_layer.postgresql.substrate import graph as store

        original = store.read_relation_page

        def intercept(connection, *args, decode, **kwargs):
            def decode_during_write(head, participants):
                nonlocal fired
                participant_reads.append(
                    connection.in_transaction
                    if self.placeholder == "?"
                    else connection.info.transaction_status.name == "INTRANS"
                )
                if not fired:
                    fired = True
                    # The writer is an independent client of the selected pool.
                    # A nested writable lease on this reader's thread is denied.
                    with ThreadPoolExecutor(max_workers=1) as other_client:
                        other_client.submit(mutate).result(timeout=10)
                return decode(head, participants)

            return original(connection, *args, decode=decode_during_write, **kwargs)

        with patch.object(store, "read_relation_page", intercept):
            result = self.inspect()
        self.assertTrue(fired)
        self.assertTrue(all(participant_reads))
        self.assertIsNone(result.database_error)
        self.assertEqual([value.role for value in result.relations[0].participants], ["same"] * 3)
        self.assertEqual(committed, self.placeholder == "%s")
        if committed:
            subsequent = self.inspect()
            self.assertEqual(
                [value.role for value in subsequent.relations[0].participants], ["changed"] * 3
            )

    def test_foreign_pin_does_not_disclose_relations(self):
        self.create()
        self.assert_unavailable(self.inspect(self.foreign()))


class SQLiteSelectedRelationInspectionTests(_RelationCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(self.root)
        self.absent_home = self.root / "absent"
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()
        self.writer = self.storage

    def foreign(self):
        other = self.root / "foreign"
        initialize_selected_core(other)
        with select_core_storage(other) as selected:
            return replace(self.storage, path=selected.conversation_storage().path)


class PostgreSQLSelectedRelationInspectionTests(_RelationCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.absent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.storage = self.provider()
        self.writer = self.provider(operator=True)

    def foreign(self):
        return replace(self.storage, expected_store_id=str(uuid4()))
