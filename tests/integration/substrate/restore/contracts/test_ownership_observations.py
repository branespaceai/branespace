"""Ownership facts are shared only inside one immutable selected read phase."""

from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.persistence.test_personal_turn_storage import PersonalTurnContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class _RollbackFixture(Exception):
    pass


class OwnershipObservationContract:
    initialize = PersonalTurnContract.initialize
    create = PersonalTurnContract.create
    args = PersonalTurnContract.args

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.storage = self.provider()
        self.initialize()

    def delete_projection(self, session, resource_id):
        table = "[__core__].[resource_ownerships]" if self.dialect == "sqlserver" else "resource_ownerships"
        bind = ":resource_id" if self.dialect in ("sqlite", "oracle") else "%(resource_id)s"
        sql = f"DELETE FROM {table} WHERE resource_id={bind}"
        if self.dialect in ("sqlite", "postgresql"):
            session._connection.execute(sql, {"resource_id": resource_id}).close()
        else:
            module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
            module.execute(session._connection, sql, {"resource_id": resource_id})

    def test_scalar_ownership_acquires_projection_and_canonical_graph_together(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            expected = session.ownership.get_owned(turn.conversation_id, self.principal)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
              owner.admitted_read() as (session, _)):
            with meter.enabled(), meter.measure("scalar_owner"):
                actual = session.ownership.get_owned(
                    turn.conversation_id, self.principal, brane_type="core.conversation",
                )
            self.assertEqual(actual, expected)
            resource = session.ownership._require_ownership_fact(actual)
            self.assertEqual(resource, session.branes.get_brane(turn.conversation_id))
            self.assertIsNone(session.ownership.get_owned(str(uuid4()), self.principal))
            self.assertIsNone(session.ownership.get_owned(
                turn.conversation_id, PrincipalScope(str(uuid4()), str(uuid4())),
            ))
            # Model a missing canonical brane without disabling native foreign
            # keys: the projection must still reach the original refusal path.
            module = import_module(type(session.ownership).__module__)
            query = module._OWNED_RESOURCE_QUERY
            omitted = query.replace("n.id=o.resource_id", "n.id=o.resource_id AND 1=0")
            self.assertNotEqual(omitted, query)
            with (patch.object(module, "_OWNED_RESOURCE_QUERY", omitted),
                  self.assertRaises(ResourceAuthorityError)):
                session.ownership._get_owned(turn.conversation_id, self.principal)
        report = meter.report()
        self.assertTrue(report["valid"])
        if self.dialect == "sqlite":
            # One unchanged exclusion query and one complete ownership graph.
            self.assertEqual(report["windows"]["scalar_owner"]["product"]["execute"], 2)

    def test_exact_ownership_set_preserves_alignment_and_original_native_owner(self):
        turns = (self.create(), self.create())
        identities = tuple(turn.conversation_id for turn in turns)
        self.assertEqual(len(set(identities)), 2)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            foreign_connection, foreign_transactions = session._connection, session.transactions
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            store = session.ownership
            with meter.enabled(), meter.measure("pure_selectors"):
                self.assertEqual(store.get_owned_many((), self.principal), ())
                for value in ([identities[0]], identities * 2, (True,), tuple(str(uuid4()) for _ in range(101))):
                    with self.assertRaises(ResourceAuthorityError):
                        store.get_owned_many(value, self.principal)
                for attribute, value in (("_connection", foreign_connection),
                                         ("_transactions", foreign_transactions)):
                    with patch.object(store, attribute, value), self.assertRaises(TransactionScopeError):
                        store.get_owned_many(identities, self.principal)
            missing = str(uuid4())
            selected = (identities[1], missing, identities[0])
            expected = tuple(store.get_owned(identity, self.principal) for identity in selected)
            self.assertEqual(store.get_owned_many(selected, self.principal), expected)
            self.assertEqual(store.get_owned_many(selected, PrincipalScope(str(uuid4()), str(uuid4()))), (None,) * 3)
            exclusions = import_module(f"branespace.data_layer.{self.dialect}.runtime.exclusions")
            with patch.object(exclusions, "excluded_conversation_ids", return_value=(identities[1],)):
                self.assertEqual(store.get_owned_many(selected, self.principal), (None, None, expected[2]))
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["windows"].get("pure_selectors", {}).get("product", {}).get("execute", 0), 0)

        with (self.assertRaises(TransactionScopeError),
                self.storage.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, _, _)):
            store = session.ownership
            original = store._require_ownership_facts
            def mutate_after_graph(facts):
                original(facts)
                session.events.append(event_type="fixture.ownership.set.unowned", source="fixture.test",
                    actor_id="fixture.actor", payload={"schema_version": 1})
            with patch.object(store, "_require_ownership_facts", mutate_after_graph):
                store.get_owned_many(identities, self.principal)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events_by_type(
                event_types=("fixture.ownership.set.unowned",)), ())

        with (self.assertRaises(_RollbackFixture), self.storage.session() as session,
                session.transaction()):
            table = "[__core__].[branes]" if self.dialect == "sqlserver" else "branes"
            bind = ":resource_id" if self.dialect in ("sqlite", "oracle") else "%(resource_id)s"
            sql = f"UPDATE {table} SET brane_type='fixture.other' WHERE id={bind}"
            if self.dialect in ("sqlite", "postgresql"):
                session._connection.execute(sql, {"resource_id": identities[1]}).close()
            else:
                import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                    session._connection, sql, {"resource_id": identities[1]})
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned_many(identities, self.principal)
            raise _RollbackFixture

    def test_scalar_graph_keeps_missing_and_ambiguous_canonical_evidence_visible(self):
        from branespace.kernel.domain.substrate.branes import RelationParticipant
        from branespace.kernel.services.branes.service import BraneRegistryService

        turn, other = self.create(), self.create()
        with self.storage.session() as session, session.transaction() as scope:
            graph = BraneRegistryService(branes=session.branes, relations=session.relations,
                                         events=session.events, transactions=session.transactions)
            unrelated = graph.create_relation_in_current_transaction(
                scope=scope, relation_type="fixture.unrelated",
                participants=(RelationParticipant("resource", "brane", turn.conversation_id, 1),
                              RelationParticipant("other", "brane", self.principal.principal_id, 2)),
                actor_id="fixture.actor",
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            ownership = session.ownership.get_owned(turn.conversation_id, self.principal)
            foreign = session.ownership.get_owned(other.conversation_id, self.principal)
        bind = (lambda name: ":" + name) if self.dialect in ("sqlite", "oracle") else (
            lambda name: f"%({name})s"
        )
        def table(name):
            return f"[__core__].[{name}]" if self.dialect == "sqlserver" else name
        cases = (
            ("resource_ownerships", "UPDATE {table} SET ownership_relation_id=" + bind("value")
             + " WHERE resource_id=" + bind("id"), turn.conversation_id, unrelated.id),
            ("resource_ownerships", "UPDATE {table} SET source_event_id=" + bind("value")
             + " WHERE resource_id=" + bind("id"), turn.conversation_id, unrelated.source_event_id),
            ("branes", "UPDATE {table} SET source_event_id=" + bind("value")
             + " WHERE id=" + bind("id"), turn.conversation_id, foreign.source_event_id),
            ("relation_participants", "DELETE FROM {table} WHERE relation_id=" + bind("id")
             + " AND role='owner'", ownership.ownership_relation_id, None),
            ("relation_participants", "UPDATE {table} SET target_id=" + bind("value")
             + " WHERE relation_id=" + bind("id") + " AND role='resource'",
             foreign.ownership_relation_id, turn.conversation_id),
        )
        for name, query, identity, value in cases:
            with (self.subTest(table=name, query=query), self.assertRaises(_RollbackFixture),
                  self.storage.session() as session, session.transaction()):
                sql = query.format(table=table(name))
                parameters = {"id": identity}
                if value is not None:
                    parameters["value"] = value
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute(sql, parameters).close()
                else:
                    import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                        session._connection, sql, parameters,
                    )
                with self.assertRaises(ResourceAuthorityError):
                    session.ownership.get_owned(turn.conversation_id, self.principal)
                raise _RollbackFixture

    def test_scalar_graph_does_not_lose_the_original_callback_mutation_guard(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (self.assertRaises(TransactionScopeError),
              self.storage.phase_session(expected_history=history) as owner,
              owner.admitted_transaction() as (session, _, _)):
            store = session.ownership
            original = store._require_ownership_records
            def mutate(ownership, records):
                resource = original(ownership, records)
                session.events.append(event_type="fixture.ownership.scalar.unowned", source="fixture.test",
                                      actor_id="fixture.actor", payload={"schema_version": 1})
                return resource
            with patch.object(store, "_require_ownership_records", mutate):
                store.get_owned(turn.conversation_id, self.principal)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events_by_type(
                event_types=("fixture.ownership.scalar.unowned",)), ())

    def test_detached_ownership_is_not_reused_by_writers_or_later_read_phases(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            first = session.ownership.get_owned(turn.conversation_id, self.principal)
            self.assertIsNotNone(first)
            expected_event = first.source_event_id
            object.__setattr__(first, "source_event_id", str(uuid4()))
            with meter.enabled(), meter.measure("same_phase"):
                again = session.ownership.get_owned(turn.conversation_id, self.principal)
            self.assertEqual(again.source_event_id, expected_event)
            self.assertIsNot(again, first)
            foreign = PrincipalScope(str(uuid4()), str(uuid4()))
            self.assertIsNone(session.ownership.get_owned(turn.conversation_id, foreign))
            class SimilarString(str):
                pass
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned(SimilarString(turn.conversation_id), self.principal)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"].get("same_phase", {}).get("product", {}).get("execute", 0), 0)

        with (self.assertRaises(_RollbackFixture),
                self.storage.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, _, _)):
            self.assertIsNotNone(session.ownership.get_owned(turn.conversation_id, self.principal))
            self.delete_projection(session, turn.conversation_id)
            self.assertIsNone(session.ownership.get_owned(turn.conversation_id, self.principal))
            raise _RollbackFixture
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            self.assertIsNotNone(session.ownership.get_owned(turn.conversation_id, self.principal))
        with self.storage.session() as session, session.transaction():
            self.delete_projection(session, turn.conversation_id)
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            self.assertIsNone(session.ownership.get_owned(turn.conversation_id, self.principal))

    def test_owned_type_uses_the_same_canonical_graph_and_rejects_projection_tamper(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            untyped = session.ownership.get_owned(turn.conversation_id, self.principal)
            with meter.enabled(), meter.measure("typed_after_untyped"):
                typed = session.ownership.get_owned(
                    turn.conversation_id, self.principal, brane_type="core.conversation",
                )
                with self.assertRaises(ResourceAuthorityError):
                    session.ownership.get_owned(
                        turn.conversation_id, self.principal, brane_type="fixture.other",
                    )
                again = session.ownership.get_owned(turn.conversation_id, self.principal)
            self.assertEqual(typed, untyped)
            self.assertEqual(again, untyped)
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned(turn.conversation_id, self.principal, brane_type=True)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"].get("typed_after_untyped", {}).get("product", {}).get("execute", 0), 0)

        with (self.assertRaises(_RollbackFixture), self.storage.session() as session,
                session.transaction()):
            table = "[__core__].[branes]" if self.dialect == "sqlserver" else "branes"
            bind = ":resource_id" if self.dialect in ("sqlite", "oracle") else "%(resource_id)s"
            sql = f"UPDATE {table} SET brane_type='fixture.other' WHERE id={bind}"
            if self.dialect in ("sqlite", "postgresql"):
                session._connection.execute(sql, {"resource_id": turn.conversation_id}).close()
            else:
                module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                module.execute(session._connection, sql, {"resource_id": turn.conversation_id})
            # Matching an unchecked projection type cannot bypass its creation event.
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned(
                    turn.conversation_id, self.principal, brane_type="fixture.other",
                )
            raise _RollbackFixture
        with (self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _)):
            self.assertEqual(session.ownership.get_owned(
                turn.conversation_id, self.principal, brane_type="core.conversation",
            ), untyped)


class SQLiteOwnershipObservationTests(OwnershipObservationContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.initialize()


class PostgreSQLOwnershipObservationTests(OwnershipObservationContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"


class MySQLOwnershipObservationTests(OwnershipObservationContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleOwnershipObservationTests(OwnershipObservationContract, OracleRestoreFixture):
    dialect = "oracle"


class SQLServerOwnershipObservationTests(OwnershipObservationContract, SQLServerRestoreFixture):
    dialect = "sqlserver"
