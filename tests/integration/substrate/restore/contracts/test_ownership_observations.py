"""Ownership facts are shared only inside one immutable selected read phase."""

import sqlite3
from contextlib import ExitStack, closing
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.data_layer.common.agent_custody.inputs.recovery_lookup import (
    locator as recovery_locator,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.relevance.storage.fixture import (
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
)
from tests.integration.substrate.persistence.test_personal_turn_storage import PersonalTurnContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home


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
        table = (
            "[__core__].[resource_ownerships]"
            if self.dialect == "sqlserver"
            else "resource_ownerships"
        )
        bind = ":resource_id" if self.dialect in ("sqlite", "oracle") else "%(resource_id)s"
        sql = f"DELETE FROM {table} WHERE resource_id={bind}"
        if self.dialect in ("sqlite", "postgresql"):
            session._connection.execute(sql, {"resource_id": resource_id}).close()
        else:
            module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
            module.execute(session._connection, sql, {"resource_id": resource_id})

    def test_recovery_locator_keeps_canonical_resource_and_rejects_extra_claims(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            ownership = session.ownership.get_owned(turn.conversation_id, self.principal)
            original = session.events.get_event(ownership.source_event_id)
            store = session.personal_inputs.bound(self.principal, scope)
            self.assertEqual(store._recovery_owner(turn.conversation_id), self.principal)
            bind = ":event" if self.dialect in ("sqlite", "oracle") else "%(event)s"
            sql = (
                f"SELECT {recovery_locator(self.dialect)} AS candidate FROM events WHERE id={bind}"
            )
            if self.dialect in ("sqlite", "postgresql"):
                row = session._connection.execute(sql, {"event": original.id}).fetchone()
            else:
                module = import_module(f"branespace.data_layer.{self.dialect}.database.statements")
                row = module.row(session._connection, sql, {"event": original.id})
            self.assertEqual(row["candidate"], turn.conversation_id)
        for shape in ("duplicate", "second_resource", "extra_resource_after_null", "reordered"):
            with (
                self.subTest(shape=shape),
                self.assertRaises(_RollbackFixture),
                self.storage.session() as session,
                session.transaction() as scope,
            ):
                payload = to_json_compatible(original.payload)
                payload["relation_id"] = str(uuid4())
                resource = dict(payload["participants"][0])
                if shape == "second_resource":
                    payload["participants"][0]["target_id"] = str(uuid4())
                    payload["participants"][1] = resource
                elif shape == "extra_resource_after_null":
                    payload["participants"][0]["target_id"] = str(uuid4())
                    payload["participants"].extend((None, resource))
                elif shape == "reordered":
                    payload["participants"].reverse()
                session.events.append(
                    event_type=original.event_type,
                    source=original.source,
                    actor_id=original.actor_id,
                    payload=payload,
                )
                with self.assertRaises(PendingInputConflict):
                    session.personal_inputs.bound(self.principal, scope)._recovery_owner(
                        turn.conversation_id
                    )
                raise _RollbackFixture

    def test_scalar_ownership_acquires_projection_and_canonical_graph_together(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            expected = session.ownership.get_owned(turn.conversation_id, self.principal)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            with meter.enabled(), meter.measure("scalar_owner"):
                actual = session.ownership.get_owned(
                    turn.conversation_id,
                    self.principal,
                    brane_type="core.conversation",
                )
            self.assertEqual(actual, expected)
            resource = session.ownership._require_ownership_fact(actual)
            self.assertEqual(resource, session.branes.get_brane(turn.conversation_id))
            self.assertIsNone(session.ownership.get_owned(str(uuid4()), self.principal))
            self.assertIsNone(
                session.ownership.get_owned(
                    turn.conversation_id,
                    PrincipalScope(str(uuid4()), str(uuid4())),
                )
            )
            # Model a missing canonical brane without disabling native foreign
            # keys: the projection must still reach the original refusal path.
            module = import_module(type(session.ownership).__module__)
            query = module._OWNED_RESOURCE_QUERY
            omitted = query.replace("n.id=o.resource_id", "n.id=o.resource_id AND 1=0")
            self.assertNotEqual(omitted, query)
            with (
                patch.object(module, "_OWNED_RESOURCE_QUERY", omitted),
                self.assertRaises(ResourceAuthorityError),
            ):
                session.ownership._get_owned(turn.conversation_id, self.principal)
        report = meter.report()
        self.assertTrue(report["valid"])
        if self.dialect == "sqlite":
            # Entry already supplies the exclusions. Only the ownership graph is read here.
            self.assertEqual(report["windows"]["scalar_owner"]["product"]["execute"], 1)

    def test_owned_set_shares_visit_check_but_custom_validator_keeps_native_brackets(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            phase = session.transactions._storage_phase
            with patch.object(phase, "checkpoint", wraps=phase.checkpoint) as checked:
                expected = session.ownership.get_owned_many((turn.conversation_id,), self.principal)
                self.assertEqual(len(expected), 1)
                checked.assert_not_called()
                with patch.object(
                    session.ownership,
                    "_require_ownership_facts",
                    wraps=session.ownership._require_ownership_facts,
                ):
                    self.assertEqual(
                        session.ownership.get_owned_many((turn.conversation_id,), self.principal),
                        expected,
                    )
                self.assertEqual(checked.call_count, 2)
                if self.dialect in ("oracle", "mysql", "sqlserver"):
                    native = import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    )
                    checked.reset_mock()
                    with patch.object(native, "rows", wraps=native.rows):
                        self.assertEqual(
                            session.ownership.get_owned_many(
                                (turn.conversation_id,), self.principal
                            ),
                            expected,
                        )
                    self.assertEqual(checked.call_count, 2)

    def test_private_session_reuses_only_its_unchanged_visit(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        for _ in range(2):
            with (
                self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                store = session.conversations
                first = store.get_private_session(turn.conversation_id, self.principal)
                self.assertIsNotNone(first)
                expected_title = first.title_override
                object.__setattr__(first, "title_override", "caller mutation")
                with meter.enabled(), meter.measure("unchanged_private_session"):
                    again = store.get_private_session(turn.conversation_id, self.principal)
                self.assertEqual(again.title_override, expected_title)
                self.assertIsNone(store.get_private_session(str(uuid4()), self.principal))
                with self.assertRaises(ResourceAuthorityError):
                    store.get_private_session(
                        turn.conversation_id,
                        PrincipalScope(str(uuid4()), str(uuid4())),
                    )
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(
            report["windows"]
            .get("unchanged_private_session", {})
            .get("product", {})
            .get("execute", 0),
            0,
        )

    def test_private_session_substituted_record_and_ownership_validators_refuse_first_read(self):
        from branespace.data_layer.common.transactions.query_parts import ownership
        from branespace.kernel.domain.agents.sessions import session_turns

        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        for target_name, method in (
            ("metadata", "_get_private_session"),
            ("metadata", "_private_record"),
            ("ownership", "require_private_scope"),
            ("ownership", "_require_ownership_fact"),
            ("ownership", "_require_ownership_records"),
            ("evidence", "require_relation_fact"),
            ("record", "__post_init__"),
            ("validator", "validate_uuid"),
            ("identity", "read"),
        ):
            with (
                self.subTest(target=target_name, method=method),
                self.storage.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                store = session.conversations
                self.assertIsNotNone(
                    store.get_private_session(turn.conversation_id, self.principal)
                )
                target = {
                    "metadata": store,
                    "ownership": store._ownership,
                    "evidence": ownership,
                    "record": session_turns.AgentSessionRecord,
                    "validator": session_turns,
                    "identity": store._ownership._local_identity,
                }[target_name]
                released = []
                with (
                    patch.object(
                        target, method, side_effect=ResourceAuthorityError("substituted")
                    ) as changed,
                    self.assertRaisesRegex(ResourceAuthorityError, "substituted"),
                ):
                    released.append(store.get_private_session(turn.conversation_id, self.principal))
                self.assertEqual(released, [])
                changed.assert_called_once()

    def test_private_session_rejects_mutation_before_release_and_rereads_after_rollback(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            self.assertIsNotNone(
                session.conversations.get_private_session(turn.conversation_id, self.principal)
            )
            self.delete_projection(session, turn.conversation_id)
            # A fixed read may keep its entry facts until the next native
            # checkpoint. No value crosses the phase's checked exit.
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertIsNotNone(
                session.conversations.get_private_session(turn.conversation_id, self.principal)
            )
        with self.storage.session() as session, session.transaction():
            self.delete_projection(session, turn.conversation_id)
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertIsNone(
                session.conversations.get_private_session(turn.conversation_id, self.principal)
            )

    def test_exact_ownership_set_preserves_alignment_and_original_native_owner(self):
        turns = (self.create(), self.create())
        identities = tuple(turn.conversation_id for turn in turns)
        self.assertEqual(len(set(identities)), 2)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            foreign_connection, foreign_transactions = session._connection, session.transactions
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.ownership
            with meter.enabled(), meter.measure("pure_selectors"):
                self.assertEqual(store.get_owned_many((), self.principal), ())
                for value in (
                    [identities[0]],
                    identities * 2,
                    (True,),
                    tuple(str(uuid4()) for _ in range(101)),
                ):
                    with self.assertRaises(ResourceAuthorityError):
                        store.get_owned_many(value, self.principal)
                for attribute, value in (
                    ("_connection", foreign_connection),
                    ("_transactions", foreign_transactions),
                ):
                    with (
                        patch.object(store, attribute, value),
                        self.assertRaises(TransactionScopeError),
                    ):
                        store.get_owned_many(identities, self.principal)
            missing = str(uuid4())
            selected = (identities[1], missing, identities[0])
            expected = tuple(store.get_owned(identity, self.principal) for identity in selected)
            self.assertEqual(store.get_owned_many(selected, self.principal), expected)
            self.assertEqual(
                store.get_owned_many(selected, PrincipalScope(str(uuid4()), str(uuid4()))),
                (None,) * 3,
            )
            exclusions = import_module(f"branespace.data_layer.{self.dialect}.runtime.exclusions")
            with patch.object(
                exclusions, "excluded_conversation_ids", return_value=(identities[1],)
            ):
                self.assertEqual(
                    store.get_owned_many(selected, self.principal), (None, None, expected[2])
                )
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(
            meter.report()["windows"]
            .get("pure_selectors", {})
            .get("product", {})
            .get("execute", 0),
            0,
        )

        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            store = session.ownership
            original = store._require_ownership_facts

            def mutate_after_graph(facts):
                original(facts)
                session.events.append(
                    event_type="fixture.ownership.set.unowned",
                    source="fixture.test",
                    actor_id="fixture.actor",
                    payload={"schema_version": 1},
                )

            with patch.object(store, "_require_ownership_facts", mutate_after_graph):
                store.get_owned_many(identities, self.principal)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(event_types=("fixture.ownership.set.unowned",)),
                (),
            )

        with (
            self.assertRaises(_RollbackFixture),
            self.storage.session() as session,
            session.transaction(),
        ):
            table = "[__core__].[branes]" if self.dialect == "sqlserver" else "branes"
            bind = ":resource_id" if self.dialect in ("sqlite", "oracle") else "%(resource_id)s"
            sql = f"UPDATE {table} SET brane_type='fixture.other' WHERE id={bind}"
            if self.dialect in ("sqlite", "postgresql"):
                session._connection.execute(sql, {"resource_id": identities[1]}).close()
            else:
                import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                    session._connection, sql, {"resource_id": identities[1]}
                )
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned_many(identities, self.principal)
            raise _RollbackFixture

    def test_scalar_graph_keeps_missing_and_ambiguous_canonical_evidence_visible(self):
        from branespace.kernel.domain.substrate.branes import RelationParticipant
        from branespace.kernel.services.branes.service import BraneRegistryService

        turn, other = self.create(), self.create()
        with self.storage.session() as session, session.transaction() as scope:
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            unrelated = graph.create_relation_in_current_transaction(
                scope=scope,
                relation_type="fixture.unrelated",
                participants=(
                    RelationParticipant("resource", "brane", turn.conversation_id, 1),
                    RelationParticipant("other", "brane", self.principal.principal_id, 2),
                ),
                actor_id="fixture.actor",
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            ownership = session.ownership.get_owned(turn.conversation_id, self.principal)
            foreign = session.ownership.get_owned(other.conversation_id, self.principal)
        bind = (
            (lambda name: ":" + name)
            if self.dialect in ("sqlite", "oracle")
            else (lambda name: f"%({name})s")
        )

        def table(name):
            return f"[__core__].[{name}]" if self.dialect == "sqlserver" else name

        cases = (
            (
                "resource_ownerships",
                "UPDATE {table} SET ownership_relation_id="
                + bind("value")
                + " WHERE resource_id="
                + bind("id"),
                turn.conversation_id,
                unrelated.id,
            ),
            (
                "resource_ownerships",
                "UPDATE {table} SET source_event_id="
                + bind("value")
                + " WHERE resource_id="
                + bind("id"),
                turn.conversation_id,
                unrelated.source_event_id,
            ),
            (
                "branes",
                "UPDATE {table} SET source_event_id=" + bind("value") + " WHERE id=" + bind("id"),
                turn.conversation_id,
                foreign.source_event_id,
            ),
            (
                "relation_participants",
                "DELETE FROM {table} WHERE relation_id=" + bind("id") + " AND role='owner'",
                ownership.ownership_relation_id,
                None,
            ),
            (
                "relation_participants",
                "UPDATE {table} SET target_id="
                + bind("value")
                + " WHERE relation_id="
                + bind("id")
                + " AND role='resource'",
                foreign.ownership_relation_id,
                turn.conversation_id,
            ),
        )
        for name, query, identity, value in cases:
            with (
                self.subTest(table=name, query=query),
                self.assertRaises(_RollbackFixture),
                self.storage.session() as session,
                session.transaction(),
            ):
                sql = query.format(table=table(name))
                parameters = {"id": identity}
                if value is not None:
                    parameters["value"] = value
                if self.dialect in ("sqlite", "postgresql"):
                    session._connection.execute(sql, parameters).close()
                else:
                    import_module(
                        f"branespace.data_layer.{self.dialect}.database.statements"
                    ).execute(
                        session._connection,
                        sql,
                        parameters,
                    )
                with self.assertRaises(ResourceAuthorityError):
                    session.ownership.get_owned(turn.conversation_id, self.principal)
                raise _RollbackFixture

    def test_scalar_graph_does_not_lose_the_original_callback_mutation_guard(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            store = session.ownership
            original = store._require_ownership_records

            def mutate(ownership, records):
                resource = original(ownership, records)
                session.events.append(
                    event_type="fixture.ownership.scalar.unowned",
                    source="fixture.test",
                    actor_id="fixture.actor",
                    payload={"schema_version": 1},
                )
                return resource

            with patch.object(store, "_require_ownership_records", mutate):
                store.get_owned(turn.conversation_id, self.principal)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=("fixture.ownership.scalar.unowned",)
                ),
                (),
            )

    def test_detached_ownership_is_not_reused_by_writers_or_later_read_phases(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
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
        self.assertEqual(
            report["windows"].get("same_phase", {}).get("product", {}).get("execute", 0), 0
        )

        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, _, _),
        ):
            self.assertIsNotNone(session.ownership.get_owned(turn.conversation_id, self.principal))
            self.delete_projection(session, turn.conversation_id)
            # Fixed getters borrow this read segment. The next callback/exit
            # checkpoint rejects an unowned mutation before any value releases.
            session.transactions._storage_phase.finish()
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertIsNotNone(session.ownership.get_owned(turn.conversation_id, self.principal))
        with self.storage.session() as session, session.transaction():
            self.delete_projection(session, turn.conversation_id)
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertIsNone(session.ownership.get_owned(turn.conversation_id, self.principal))

    def test_owned_type_uses_the_same_canonical_graph_and_rejects_projection_tamper(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            untyped = session.ownership.get_owned(turn.conversation_id, self.principal)
            with meter.enabled(), meter.measure("typed_after_untyped"):
                typed = session.ownership.get_owned(
                    turn.conversation_id,
                    self.principal,
                    brane_type="core.conversation",
                )
                with self.assertRaises(ResourceAuthorityError):
                    session.ownership.get_owned(
                        turn.conversation_id,
                        self.principal,
                        brane_type="fixture.other",
                    )
                again = session.ownership.get_owned(turn.conversation_id, self.principal)
            self.assertEqual(typed, untyped)
            self.assertEqual(again, untyped)
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned(turn.conversation_id, self.principal, brane_type=True)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(
            report["windows"].get("typed_after_untyped", {}).get("product", {}).get("execute", 0), 0
        )

        with (
            self.assertRaises(_RollbackFixture),
            self.storage.session() as session,
            session.transaction(),
        ):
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
                    turn.conversation_id,
                    self.principal,
                    brane_type="fixture.other",
                )
            raise _RollbackFixture
        with (
            self.storage.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                session.ownership.get_owned(
                    turn.conversation_id,
                    self.principal,
                    brane_type="core.conversation",
                ),
                untyped,
            )


class SQLiteOwnershipObservationTests(OwnershipObservationContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.initialize()

    def test_recovery_owner_work_does_not_grow_with_unrelated_ownerships(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            ownership = session.ownership.get_owned(turn.conversation_id, self.principal)
            original = session.events.get_event(ownership.source_event_id)
            native = native_sqlite_connection(session._connection)
            store = session.personal_inputs.bound(self.principal, scope)

            def measure():
                steps = []
                native.set_progress_handler(lambda: steps.append(1) or 0, 1)
                try:
                    self.assertEqual(store._recovery_owner(turn.conversation_id), self.principal)
                finally:
                    native.set_progress_handler(None, 0)
                return len(steps)

            payload = to_json_compatible(original.payload)
            for count in (100, 900):
                for _ in range(count):
                    payload["relation_id"] = str(uuid4())
                    payload["participants"][0]["target_id"] = str(uuid4())
                    session.events.append(
                        event_type=original.event_type,
                        source=original.source,
                        actor_id=original.actor_id,
                        payload=payload,
                    )
                if count == 100:
                    before = measure()
            after = measure()
            self.assertLessEqual(after, before * 1.1, (before, after))
            self.assertGreater(before, 0)


class PostgreSQLOwnershipObservationTests(OwnershipObservationContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"


class MySQLOwnershipObservationTests(OwnershipObservationContract, MySQLRestoreFixture):
    dialect = "mysql"

    def test_recovery_owner_requires_direct_string_fields_on_one_participant(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            target = turn.conversation_id
            ownership = session.ownership.get_owned(target, self.principal)
            original = session.events.get_event(ownership.source_event_id)
            resource = dict(original.payload["participants"][0])
            for participants in (
                resource,
                [[resource]],
                [dict(resource, role=["resource"])],
                [dict(resource, target_id=[target])],
                [dict(resource, role="Resource")],
                [dict(resource, target_id=target + " ")],
                [dict(resource, role=None)],
                [dict(resource, target_id=1)],
                [dict(resource, target_id=str(uuid4())), dict(resource, role="owner")],
            ):
                payload = to_json_compatible(original.payload)
                payload.update(relation_id=str(uuid4()), participants=participants)
                session.events.append(
                    event_type=original.event_type,
                    source=original.source,
                    actor_id=original.actor_id,
                    payload=payload,
                )
            store = session.personal_inputs.bound(self.principal, scope)
            self.assertEqual(store._recovery_owner(target), self.principal)


class OracleOwnershipObservationTests(OwnershipObservationContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_recovery_and_private_ownership_plans_use_indexed_candidates(self):
        from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
            private_ownership_parts,
        )
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.oracle.database.statements import rows
        from branespace.data_layer.oracle.governance.identity.ownership import _FACT_COLUMNS

        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            store = session.personal_inputs.bound(self.principal, scope)
            self.assertEqual(store._recovery_owner(turn.conversation_id), self.principal)
            session.ownership.get_owned(turn.conversation_id, self.principal)
            sql, values = statement(
                private_ownership_parts(
                    turn.conversation_id, dialect="oracle", ownership_columns=_FACT_COLUMNS
                ),
                dialect="oracle",
                maximum_rows=20,
            )
            self.assertTrue(rows(session._connection, sql, values))
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner AND (s.sql_text LIKE :recovery "
                "OR s.sql_text LIKE :scalar OR s.sql_text LIKE :private)",
                owner=self.operator.namespace,
                recovery="SELECT /*+ INDEX(events events_ownership_resource)%",
                scalar="WITH ownership_candidates AS (%",
                private="WITH iv_ownership AS (%",
            )
            plan = cursor.fetchall()
        self.assertTrue(any(name == "EVENTS_OWNERSHIP_RESOURCE" for _, _, name in plan), plan)
        self.assertFalse(
            any(
                "FULL" in (options or "")
                and name
                in {
                    "EVENTS",
                    "BRANES",
                    "RELATIONS",
                    "EVENTS_OWNERSHIP_RESOURCE",
                    "RELATION_PARTICIPANTS_TARGET_IDX",
                }
                for _, options, name in plan
            ),
            plan,
        )

    def test_bounded_ownership_batch_seeks_graph_rows(self):
        turns = (self.create(), self.create())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            owners = tuple(
                session.ownership.get_owned(turn.conversation_id, self.principal) for turn in turns
            )
            session.ownership._require_ownership_facts(owners)
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner AND s.sql_text LIKE :prefix",
                owner=self.operator.namespace,
                prefix="WITH wanted AS (%",
            )
            plan = cursor.fetchall()
        self.assertTrue(plan)
        self.assertFalse(
            any(
                operation == "TABLE ACCESS"
                and options == "FULL"
                and name in {"BRANES", "EVENTS", "RELATIONS"}
                for operation, options, name in plan
            ),
            plan,
        )


class SQLServerOwnershipObservationTests(OwnershipObservationContract, SQLServerRestoreFixture):
    dialect = "sqlserver"


class PhysicalSchemaContract:
    def advance_foreign_revision(self):
        # Publish the effect of another maintainer without notifying this process's pool.
        engine = self.record_engine
        if engine == "sqlite":
            with closing(sqlite3.connect(self.storage.path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE").close()
                connection.execute("UPDATE core_schema_current SET revision=revision+1").close()
            return
        prefix = f"branespace.data_layer.{engine}.database."
        with ExitStack() as stack:
            connection = stack.enter_context(
                import_module(prefix + "connection").open_connection(self.operator)
            )
            if engine == "postgresql":
                schema = import_module(prefix + "schema")
                stack.enter_context(schema._initialization_lock(connection, self.runtime.namespace))
                barrier = "branespace.managed:" + self.runtime.namespace + ":barrier"
                stack.enter_context(schema._custody_lock(connection, barrier))
                connection.execute("UPDATE core_schema_current SET revision=revision+1").close()
                return
            namespace = self.runtime.database if engine == "mysql" else self.runtime.namespace
            lock = import_module(prefix + "locks").session_lock
            for purpose in ("initialization", "managed:barrier"):
                stack.enter_context(lock(connection, namespace, purpose))
            table = (
                "[__core__].core_schema_current" if engine == "sqlserver" else "core_schema_current"
            )
            import_module(prefix + "statements").execute(
                connection, f"UPDATE {table} SET revision=revision+1"
            )
            if engine == "oracle":
                connection.commit()

    def test_foreign_revision_retires_the_ordinary_lease_and_reaches_joined_admission(self):
        slot = {"mysql": "resources", "sqlserver": "connections"}.get(
            self.record_engine, "connection_owner"
        )
        owner = getattr(self.storage, slot)
        with patch.object(
            owner, "require_structure_revision", wraps=owner.require_structure_revision
        ) as checked:
            with self.storage.session(readonly=True) as session:
                original_history = session.admitted_history
            previous = checked.call_args.args[1]
            self.assertIs(type(previous), int)
            self.advance_foreign_revision()
            with (
                self.assertRaises((TransactionScopeError, CoreStorageUnavailable)),
                self.storage.session(readonly=True),
            ):
                self.fail("The consumer received the old physical profile")
            self.assertEqual(checked.call_args.args[1], previous + 1)
            with self.storage.session(readonly=True) as session:
                self.assertEqual(session.admitted_history, original_history)
            checked.reset_mock()
            catalog = self.storage.runtime_catalog_facts(expected_history=original_history)
            self.assertEqual(catalog.history, original_history)
            self.assertEqual(checked.call_args.args[1], previous + 1)


class SQLitePhysicalSchemaTests(PhysicalSchemaContract, TestCase):
    record_engine = "sqlite"

    def setUp(self):
        home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.storage = self.enterContext(select_core_storage(home)).conversation_storage()


class PostgreSQLPhysicalSchemaTests(PhysicalSchemaContract, SelectedPostgreSQLRecordFixture):
    pass


class MySQLPhysicalSchemaTests(PhysicalSchemaContract, SelectedMySQLRecordFixture):
    pass


class OraclePhysicalSchemaTests(PhysicalSchemaContract, SelectedOracleRecordFixture):
    pass


class SQLServerPhysicalSchemaTests(PhysicalSchemaContract, SelectedSQLServerRecordFixture):
    pass
