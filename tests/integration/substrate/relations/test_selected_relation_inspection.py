"""Actual local relation inspection over selected SQLite and native PostgreSQL."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.composition import (
    AppRelationRegistryReader,
)
from branespace.app.services.substrate_inspection.relations.queries import list_relations
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.ports.substrate.relations import RelationReadError
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.substrate_inspection.routes import relations_router
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home

QUERY_MODULE = "branespace.app.services.substrate_inspection.relations.queries"
PRIVATE_MARKER = "private-relation-inspection-marker"


def client(home, storage):
    app = FastAPI()
    app.state.services = HttpServices(
        status_service=StaticStatusService(KernelStatus(checks=())),
        relation_registry_reader=AppRelationRegistryReader(app_home=home, storage_provider=storage),
    )
    app.include_router(relations_router)
    return TestClient(app)


class _ObservedProvider:
    def __init__(self, delegate, *, snapshot_failure=False, close_failure=False):
        self.delegate = delegate
        self.snapshot_failure = snapshot_failure
        self.close_failure = close_failure
        self.readonly_arguments = []

    def __bool__(self):
        return False

    @contextmanager
    def session(self, *, readonly=False):
        self.readonly_arguments.append(readonly)
        with self.delegate.session(readonly=readonly) as session:
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                    if self.snapshot_failure:
                        raise TransactionRollbackOutcomeUnknownError(PRIVATE_MARKER)

            with patch.object(session, "read_snapshot", snapshot):
                yield session
        if self.close_failure:
            raise OSError(PRIVATE_MARKER)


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

    def test_existing_local_http_preserves_typed_exact_target_and_complete_order(self):
        wanted = self.create(peers=(("policy", "Target"), ("device", "third")))
        self.create(target_id="target")
        other_type = self.create(target_type="policy", peers=(("device", "fourth"),))
        with client(self.absent_home, self.storage) as http:
            result = http.get(
                "/api/v1/relations", params={"target_type": "plugin", "target_id": "Target"}
            )
            typed = http.get(
                "/api/v1/relations", params={"target_type": "policy", "target_id": "Target"}
            )
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertIsNone(body["database_error"])
        self.assertEqual([row["id"] for row in body["relations"]], [wanted.id])
        self.assertEqual(
            [
                (row["position"], row["role"], row["target_type"], row["target_id"])
                for row in body["relations"][0]["participants"]
            ],
            [
                (1, "same", "plugin", "Target"),
                (2, "same", "policy", "Target"),
                (3, "same", "device", "third"),
            ],
        )
        self.assertEqual(
            {row["id"] for row in typed.json()["relations"]}, {wanted.id, other_type.id}
        )
        self.assertFalse(self.absent_home.exists())

    def test_limit_counts_invalid_rows_and_orders_equal_timestamps_by_exact_id(self):
        records = [
            self.create(relation_id=value) for value in ("a-relation", "Z-relation", "é-relation")
        ]
        ordered = sorted(records, key=lambda value: value.id)
        for record in records:
            self.update(
                f"UPDATE relations SET created_at={self.placeholder} WHERE id={self.placeholder}",
                ("2026-10-06T00:00:00Z", record.id),
            )
        self.update(
            f"DELETE FROM relation_participants WHERE relation_id={self.placeholder} AND position=2",
            (ordered[0].id,),
        )
        self.update(
            f"UPDATE relation_participants SET role={self.placeholder} WHERE relation_id={self.placeholder}",
            (PRIVATE_MARKER, ordered[0].id),
        )
        result = self.inspect(limit=2)
        self.assertIsNone(result.database_error)
        self.assertEqual([row.id for row in result.relations], [ordered[1].id])
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_relation_count, 1)
        invalid = result.invalid_relations[0]
        self.assertEqual(invalid.relation_id, ordered[0].id)
        self.assertEqual(invalid.error, "relation invalid")
        self.assertNotIn(PRIVATE_MARKER, repr(result))
        self.assertNotIn(ordered[2].id, repr(result))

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

    def test_explicit_falsey_native_provider_does_not_open_home_or_fallback(self):
        expected = self.create()
        observed = _ObservedProvider(self.storage)
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("fallback"),
        ):
            result = self.inspect(observed)
        self.assertIsNone(result.database_error)
        self.assertEqual([value.id for value in result.relations], [expected.id])
        self.assertEqual(observed.readonly_arguments, [True])
        self.assertFalse(self.absent_home.exists())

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

    def test_snapshot_or_session_refusal_discards_all_rows(self):
        self.create()
        for keywords in ({"snapshot_failure": True}, {"close_failure": True}):
            with self.subTest(keywords=keywords):
                self.assert_unavailable(self.inspect(_ObservedProvider(self.storage, **keywords)))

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

    def test_absent_or_unselected_home_cannot_create_or_fall_back(self):
        for home in (self.absent_home, self.root / "bare"):
            if home.name == "bare":
                initialize_database(home)
            self.assert_unavailable(
                list_relations(home=home, target_type="plugin", target_id="Target")
            )
        self.assertFalse(self.absent_home.exists())


class PostgreSQLSelectedRelationInspectionTests(_RelationCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.absent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.storage = self.provider()
        self.writer = self.provider(operator=True)

    def foreign(self):
        return replace(self.storage, expected_store_id=str(uuid4()))
