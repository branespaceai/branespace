"""The selected session owns exact consent, replay and rollback on each engine."""

import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from threading import Barrier
from unittest.mock import patch

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    connection_binding_digest,
    connection_created_payload,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    CONNECTION_ID,
    EPOCH,
    approval_payload,
    operation_payload,
    uid,
)
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.substrate.persistence import test_conversation_storage as storage


class CeremonyStoreContract:
    def owned_read_phase(self):
        from dataclasses import replace

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        options = {"expected_history": history}
        if hasattr(self.provider, "expected_identity"):
            options["expected_identity"] = history.identity
        return replace(self.provider, **options).phase_session(readonly=True)

    def arrange(self):
        clock = patch(
            "branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies.time.time_ns",
            return_value=EPOCH * 1_000_000,
        )
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.calls = []
        self.failure = None
        review = approval_payload()
        fields = dict(
            connection_id=CONNECTION_ID,
            display_name="Selected journal fixture",
            connection_type_id=review["parents"]["connection_type_id"],
            declaring_plugin_id="ai.branespace.integration.mcp",
            connection_type_digest=review["parents"]["connection_type_declaration_digest"],
            settings={"endpoint": "https://resource.example/workspace"},
            secret_refs={},
        )
        with self.provider.session() as session, session.transaction():
            connection = session.connections.create(**fields)
            event = session.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_created_payload(
                    **fields,
                    origin=ConnectionOrigin("cli", "trusted_local_command"),
                ),
            )
        self.operation = OAuthAuthorizationOperation(
            operation_payload()
            | {
                "expected_connection_revision": event.sequence,
                "connection_binding_digest": connection_binding_digest(connection),
            }
        )
        review["parents"] |= {
            "connection_revision": event.sequence,
            "connection_binding_digest": connection_binding_digest(connection),
        }
        self.approval = OAuthMetadataDiscoveryApproval(review)

    def store(self, session, *, historical=False):
        def admit(name, *args):
            if historical:
                self.fail("readback repeated admission")
            session.require_active(args[-1])
            self.calls.append(name)
            if self.failure == name:
                raise ValueError("synthetic_participant_failure")

        return session.authorization_ceremony_store(
            require_parents_current=lambda *args: admit("parents", *args),
            require_presenter_decision=lambda *args: admit("decision", *args),
            require_coordinator_start=lambda *args: admit("start", *args),
        )

    def read(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.store(session, historical=True).get_authorization(uid(2))

    def assert_current_matches_history(self, history, current):
        """Check bounded command facts against independently replayed canonical history."""
        for field in (
            "authorization_id",
            "lifecycle",
            "lease",
            "binding",
            "pointer",
            "binding_revision",
            "pointer_revision",
            "disconnect_requested",
        ):
            self.assertEqual(getattr(history, field), getattr(current, field), field)
        for field in (
            "operations",
            "approvals",
            "effects",
            "custody",
            "callbacks",
            "validations",
            "quarantines",
            "disconnects",
        ):
            for item in getattr(current, field):
                self.assertIn(item, getattr(history, field), field)
        self.assertEqual(
            current.initial_operation_id, history.operations[0].record.payload["operation_id"]
        )
        self.assertEqual(
            current.latest_operation_id, history.operations[-1].record.payload["operation_id"]
        )
        self.assertEqual(
            current.maximum_generation,
            max((item.record["generation"] for item in history.custody), default=0),
        )

    def prepare(self, operation=None, approval=None):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).prepare(
                scope=scope,
                operation=operation or self.operation,
                approval=approval or self.approval,
            )

    def decide(self, expected=None, successor="approved"):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).decide(
                scope=scope, expected=expected or self.approval, successor=successor
            )

    def consume(self, expected):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).consume(scope=scope, expected=expected)

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return tuple(
                e for e in session.events.list_events() if e.source == OPERATION_EVENT_SOURCE
            )

    def test_restart_preserves_exact_preparation_approval_consumption_and_lookup(self):
        self.assertIsNone(self.read())
        prepared = self.prepare()
        self.assert_current_matches_history(self.read(), prepared)
        self.assertEqual(self.prepare(), prepared)
        approved = self.decide()
        self.assert_current_matches_history(self.read(), approved)
        consumed = self.consume(approved.approvals[0])
        self.assertEqual(consumed.lifecycle.state, "authorizing")
        self.assert_current_matches_history(self.read(), consumed)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = self.store(session, historical=True)
            self.assertEqual(journal.get_operation(uid(1)), consumed.operations[0])
            self.assert_current_matches_history(
                journal.get_for_connection(
                    CONNECTION_ID, self.operation.payload["authorization_profile_id"]
                ),
                consumed,
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved.approvals[0])
        self.assert_current_matches_history(self.read(), consumed)

    def test_no_effect_cancellation_is_durable_and_never_consumes_again(self):
        self.prepare()
        current = self.consume(self.decide().approvals[0])
        with self.provider.session() as session, session.transaction() as scope:
            result = self.store(session).cancel_before_exchange(
                scope=scope,
                expected_operation=current.operations[0],
                diagnostic_code="cancelled",
            )
        self.assertEqual(result.lifecycle.state, "absent")
        self.assertEqual(result.operations[0].state.outcome, "no_effect")
        self.assert_current_matches_history(self.read(), result)

    def test_current_rows_are_shared_only_until_the_owned_phase_ends(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition import current

        expected = self.prepare()
        with patch.object(current, "load", wraps=current.load) as acquired:
            with self.owned_read_phase() as owner, owner.admitted_read() as (session, _):
                first = self.store(session, historical=True).get_current(uid(2))
                before = acquired.call_count
                self.assertGreater(before, 0)
                second = self.store(session, historical=True).get_current(uid(2))
                self.assertEqual(acquired.call_count, before)
                self.assertEqual(first, expected)
                self.assertEqual(second, expected)
                object.__setattr__(first, "authorization_id", "mutated return")
                self.assertEqual(self.store(session, historical=True).get_current(uid(2)), expected)
                for invalid in ({}, [], True):
                    with (
                        self.subTest(selector=invalid),
                        self.assertRaises(AuthorizationCeremonyUnavailable),
                    ):
                        self.store(session, historical=True)._projection.current(
                            binding_digest=invalid
                        )
            changed = self.decide()
            with self.owned_read_phase() as owner, owner.admitted_read() as (session, _):
                self.assertEqual(self.store(session, historical=True).get_current(uid(2)), changed)
                self.assertGreater(acquired.call_count, before)

    def test_current_rows_revalidate_graph_after_a_different_writer_changes_it(self):
        from uuid import UUID, uuid5

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
            OAUTH_OPERATION_RELATION,
        )

        expected = self.prepare()
        with self.owned_read_phase() as owner, owner.admitted_read() as (session, _):
            self.assertEqual(self.store(session, historical=True).get_current(uid(2)), expected)
        with self.provider.session() as session, session.transaction():
            self.erase_projection(session, str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION)))
        with (
            self.owned_read_phase() as owner,
            owner.admitted_read() as (session, _),
            self.assertRaises(AuthorizationCeremonyUnavailable),
        ):
            self.store(session, historical=True).get_current(uid(2))

    def test_failed_admission_and_expired_approval_preserve_exact_history(self):
        before = self.prepare()
        self.failure = "decision"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decide()
        self.assert_current_matches_history(self.read(), before)
        self.failure = None
        approved = self.decide()
        self.failure = "start"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.consume(approved.approvals[0])
        self.assert_current_matches_history(self.read(), approved)
        self.failure = None
        self.clock.return_value = (EPOCH + 121_000) * 1_000_000
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved.approvals[0])
        self.assert_current_matches_history(self.read(), approved)

    def test_partial_mutation_rolls_back_even_if_caller_catches_failure(self):
        self.prepare()
        approved = self.decide()
        with self.provider.session() as session, session.transaction() as scope:
            store = self.store(session)
            append = store._append

            def failed(kind, payload):
                result = append(kind, payload)
                if kind.endswith("lifecycle.transitioned"):
                    raise ValueError("synthetic_partial_write")
                return result

            with (
                patch.object(store, "_append", failed),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                store.consume(scope=scope, expected=approved.approvals[0])
        self.assert_current_matches_history(self.read(), approved)

    @contextmanager
    def rollback_trial(self, journal):
        # Native adapters own their savepoint dialect and unknown-outcome rules.
        manager = journal._transactions
        if hasattr(manager, "savepoint"):
            with manager.savepoint():
                yield
            return
        journal._db.execute("SAVEPOINT ceremony_read_trial")
        try:
            yield
        finally:
            journal._db.execute("ROLLBACK TO SAVEPOINT ceremony_read_trial")
            journal._db.execute("RELEASE SAVEPOINT ceremony_read_trial")

    def test_coherent_reads_never_retain_a_savepoint_rolled_back_approval(self):
        expected = self.prepare()
        for enter_after_write in (False, True):
            with (
                self.subTest(enter_after_write=enter_after_write),
                self.provider.session() as session,
                session.transaction() as scope,
                ExitStack() as reads,
            ):
                journal = self.store(session)
                if not enter_after_write:
                    reads.enter_context(journal.coherent_reads(scope))
                    self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
                with (
                    self.assertRaisesRegex(RuntimeError, "rollback trial"),
                    self.rollback_trial(journal),
                ):
                    approved = journal.decide(
                        scope=scope, expected=self.approval, successor="approved"
                    )
                    if enter_after_write:
                        reads.enter_context(journal.coherent_reads(scope))
                    self.assert_current_matches_history(journal.get_authorization(uid(2)), approved)
                    self.assert_current_matches_history(journal.get_authorization(uid(2)), approved)
                    raise RuntimeError("rollback trial")
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
        self.assert_current_matches_history(self.read(), expected)

    def test_coherent_reads_recheck_raw_graph_changes_and_live_parent_admission(self):
        from uuid import UUID, uuid5

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
            OAUTH_OPERATION_RELATION,
        )

        expected = self.prepare()
        with self.provider.session() as session, session.transaction() as scope:
            journal = self.store(session)
            with journal.coherent_reads(scope):
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
                self.failure = "parents"
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    journal.decide(scope=scope, expected=self.approval, successor="approved")
                self.failure = None
                relation_id = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
                self.erase_projection(session, relation_id)
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    journal.get_authorization(uid(2))
                self.assertEqual(journal.rebuild(scope=scope, authorization_id=uid(2)), expected)
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
        self.assert_current_matches_history(self.read(), expected)

    def test_foreign_and_closed_scopes_cannot_write(self):
        with self.provider.session() as session:
            journal = self.store(session)
            with self.assertRaises(TransactionScopeError):
                journal.prepare(
                    scope=TransactionScope(), operation=self.operation, approval=self.approval
                )
            with session.transaction() as closed:
                pass
            with self.assertRaises(TransactionScopeError):
                journal.prepare(scope=closed, operation=self.operation, approval=self.approval)
        self.assertIsNone(self.read())

    def test_duplicate_operation_reservations_fail_closed_after_restart(self):
        self.prepare()
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.operation),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_history_dependency_batch_keeps_foreign_effect_collision_and_original_reader(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
            HistoryDependencies,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
            EFFECT_RESERVED_EVENT,
        )

        self.prepare()
        effect_id = uid(90)
        with self.provider.session() as session, session.transaction():
            collision = session.events.append(
                event_type=EFFECT_RESERVED_EVENT,
                source="fixture.foreign.source",
                actor_id="local.node.operator",
                payload={"effect_id": effect_id},
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = self.store(session, historical=True)
            facts = journal._facts(uid(2)) + (
                SimpleNamespace(payload={"effect_id": effect_id}, event_type="fixture", sequence=1),
            )
            batch = journal._history_dependencies(facts)
            self.assertIs(type(batch), HistoryDependencies)
            expected = journal._reservation(uid(1))
            self.assertEqual(batch._reservation(uid(1)), expected)
            self.assertEqual(batch._effect_reservation_ids(effect_id), (collision.id,))
            self.assertEqual(
                batch._effect_reservation_ids(effect_id), journal._effect_reservation_ids(effect_id)
            )
            batch._require_single_identity(self.operation)
            with patch.object(journal, "_reservation", side_effect=ValueError("custom dependency")):
                self.assertIs(journal._history_dependencies(facts), journal)

    def test_unknown_future_fact_is_never_treated_as_absent(self):
        self.prepare()
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.connection_authorization.oauth.future",
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"authorization_id": uid(2), "operation_id": uid(1)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_owned_graph_repair_preserves_all_canonical_facts(self):
        from uuid import UUID, uuid5

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
            OAUTH_OPERATION_RELATION,
        )

        expected = self.prepare()
        before = self.facts()
        relation_id = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        with self.provider.session() as session, session.transaction():
            self.erase_projection(session, relation_id)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()
        with self.provider.session() as session, session.transaction() as scope:
            repaired = self.store(session, historical=True).rebuild(
                scope=scope, authorization_id=uid(2)
            )
        self.assertEqual(repaired, expected)
        self.assert_current_matches_history(self.read(), expected)
        self.assertEqual(self.facts(), before)

    def test_graph_rowset_overflow_and_bind_fallback_preserve_complete_history(self):
        import sys

        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )

        self.prepare()
        expected, events = self._read_graph_audit(), self.facts()
        original = ceremony_graph_reads._GraphReadBatch._load_set.__code__
        for limit in ("_SET_ROWS", "_BIND_BATCH"):
            with self.subTest(limit=limit), patch.object(ceremony_graph_reads, limit, 1):
                outcomes = []

                def observe(frame, event, value, outcomes=outcomes):
                    if event == "return" and frame.f_code is original:
                        outcomes.append(value)

                self.assertIsNone(sys.getprofile())
                sys.setprofile(observe)
                try:
                    actual = self._read_graph_audit()
                finally:
                    sys.setprofile(None)
                self.assertTrue(outcomes, "The native reader must exercise the graph batch.")
                self.assertTrue(all(value is False for value in outcomes))
                self.assertEqual(actual, expected)
                self.assertEqual(self.facts(), events)

    def _read_graph_audit(self):
        # Inspect the native canonical replay directly. SQLite's independent
        # immutable replay memo can otherwise renew recorded SQL without
        # entering a new graph batch, which would not exercise these branches.
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.store(session, historical=True)._audit_state(uid(2))

    def test_graph_rowset_rejects_malformed_foreign_touching_relation(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )
        from branespace.kernel.domain.substrate.branes import (
            BraneValidationError,
            RelationParticipant,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService
        from tests.integration.extensions.catalogs.test_selected_client_selections import (
            write_graph_fixture,
        )

        self.prepare()
        expected = self.read()
        with self.provider.session() as session, session.transaction() as scope:
            service = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            foreign = service.create_relation_in_current_transaction(
                scope=scope,
                relation_type="fixture.foreign.touching",
                actor_id="local.node.operator",
                participants=(
                    RelationParticipant("authorization", "brane", uid(2), 1),
                    RelationParticipant("operation", "brane", uid(1), 2),
                ),
            )
        # A valid unrelated schema does not affect this authorization. Its
        # malformed participants must still be decoded before schema filtering.
        self.assertEqual(self.read(), expected)
        with self.provider.session() as session, session.transaction():
            write_graph_fixture(
                session,
                "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                (foreign.id,),
            )
        for maximum in (512, 1):
            with (
                self.subTest(maximum=maximum),
                patch.object(ceremony_graph_reads, "_SET_ROWS", maximum),
                self.assertRaises((AuthorizationCeremonyUnavailable, BraneValidationError)),
            ):
                self._read_graph_audit()
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_one_decision_wins_between_independent_connections(self):
        self.prepare()
        barrier = Barrier(2)

        def decide():
            barrier.wait(5)
            try:
                return self.decide()
            except AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: decide(), range(2)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(self.read().approvals[0].payload["state"], "approved")


class SQLiteCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.SQLiteConversationStorageTests.reopen

    def test_ordinary_projection_preserves_same_writer_replay_reuse(self):
        from branespace.data_layer.sqlite.governance.authorizations import (
            ceremonies,
            ceremony_read_memo,
        )

        expected = self.prepare()
        with self.provider.session() as session, session.transaction() as scope:
            journal = self.store(session)
            with (
                journal.coherent_reads(scope),
                patch.object(
                    ceremonies, "replay_ceremony", wraps=ceremonies.replay_ceremony
                ) as replay,
            ):
                self.assertTrue(ceremony_read_memo._ordinary_journal(journal))
                first = journal.get_authorization(uid(2))
                second = journal.get_authorization(uid(2))
                self.assert_current_matches_history(first, expected)
                self.assertEqual(second, first)
                self.assertIsNot(second, first)
                self.assertEqual(replay.call_count, 1)

    def test_foreign_custom_or_active_projection_bypasses_replay_reuse(self):
        from branespace.data_layer.sqlite.governance.authorizations import (
            ceremonies,
            ceremony_read_memo,
        )

        self.prepare()
        for kind in ("foreign", "read_override", "observed", "writer"):
            with (
                self.subTest(kind=kind),
                self.provider.session() as session,
                session.transaction() as scope,
            ):
                journal = self.store(session)
                with (
                    journal.coherent_reads(scope),
                    patch.object(
                        ceremonies, "replay_ceremony", wraps=ceremonies.replay_ceremony
                    ) as replay,
                ):
                    journal.get_authorization(uid(2))
                    projection = journal._projection
                    attribute, replacement = {
                        "foreign": ("_journal", object()),
                        "read_override": ("_read", lambda *_: self.fail("Custom read used")),
                        "observed": ("_observed_phase", object()),
                        "writer": ("_scope", scope),
                    }[kind]
                    with patch.object(projection, attribute, replacement):
                        self.assertFalse(ceremony_read_memo._ordinary_journal(journal))
                        if kind == "observed":
                            with self.assertRaises(AuthorizationCeremonyUnavailable):
                                journal.get_authorization(uid(2))
                        else:
                            journal.get_authorization(uid(2))
                    self.assertEqual(replay.call_count, 1 if kind == "observed" else 2)

    def test_pristine_replay_is_invalidated_when_runtime_denies_schema_change(self):
        expected = self.prepare()
        with self.provider.session() as session, session.transaction() as scope:
            journal = self.store(session)
            with journal.coherent_reads(scope):
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)
                self.assertTrue(session.transactions.pristine_writer(scope))
                with self.rollback_trial(journal):
                    with self.assertRaises(sqlite3.DatabaseError):
                        journal._db.execute("DROP TABLE relation_participants")
                    self.assertFalse(session.transactions.pristine_writer(scope))
                self.assertFalse(session.transactions.pristine_writer(scope))
                self.assert_current_matches_history(journal.get_authorization(uid(2)), expected)

    def test_standalone_read_uses_and_closes_owned_native_snapshot(self):
        expected = self.prepare()
        with self.provider.session(readonly=True) as session:
            self.assertFalse(session._connection.in_transaction)
            current = self.store(session, historical=True).get_authorization(uid(2))
            self.assert_current_matches_history(current, expected)
            self.assertFalse(session._connection.in_transaction)

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = ?", (relation_id,))

    def setUp(self):
        storage.SQLiteConversationStorageTests.setUp(self)
        self.arrange()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = %s", (relation_id,))

    def setUp(self):
        if self._testMethodName == (
            "test_history_dependency_batch_keeps_foreign_effect_collision_and_original_reader"
        ):
            from branespace.data_layer.common.transactions.connections.leased_handles import (
                LeaseConnection,
            )

            from .fixture import RegistrationFixture

            RegistrationFixture.postgres_setup(self)
            self.assertIsNotNone(self.provider.connection_owner)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIs(type(session._connection), LeaseConnection)
            return
        storage.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()
