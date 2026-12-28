"""Adversarial pure-prefix reuse through real canonical journals and graph reads."""

import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.history import (
    ceremony_fold,
    ceremony_replay,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.codec import (
    decode_state,
    encode_state,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.reducer import (
    CeremonyReducer,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import uid
from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal as fixture
from tests.integration.extensions.authorization.lifecycle import test_refresh as refresh_fixture


class _RelationalJournal(SQLiteAuthorizationCeremonyStore):
    # SQL is supplied by the real disposable SQLite fixture. Production native
    # adapters admit only their exact ordinary readers through their own check.
    def _ordinary_reader(self):
        return True


class AuthorizationFoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = fixture.CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.prepare()
        self.store = _RelationalJournal(
            self.f.database,
            transactions=self.f.transactions,
            require_parents_current=self.f.store._parents,
            require_presenter_decision=self.f.store._decision,
            require_coordinator_start=self.f.store._start,
        )
        ceremony_fold._entries.clear()
        self.addCleanup(ceremony_fold._entries.clear)

    def replay(self, *, cached=True):
        with self.store._snapshot():
            return ceremony_replay.replay_ceremony(
                self.store,
                uid(2),
                fold_factory=ceremony_fold.NativeReplayFold if cached else None,
            )[0]

    def test_rollback_cannot_reuse_a_checkpoint_from_the_rolled_back_future(self):
        original = self.replay()
        with self.f.transactions.transaction() as scope:
            self.f.database.execute("SAVEPOINT future")
            try:
                self.store.decide(scope=scope, expected=self.f.approval, successor="approved")
                self.assertNotEqual(self.replay(), original)
            finally:
                self.f.database.execute("ROLLBACK TO future")
                self.f.database.execute("RELEASE future")
            with patch.object(
                ceremony_replay,
                "replay_operation_event",
                wraps=ceremony_replay.replay_operation_event,
            ) as replay:
                self.assertEqual(self.replay(), original)
                self.assertGreater(replay.call_count, 0)

    def test_changed_external_dependencies_are_rechecked_before_prefix_reuse(self):
        self.replay()
        for name in ("_reservation", "_require_single_identity"):
            with (
                self.subTest(name=name),
                patch.object(self.store, name, side_effect=AuthorizationCeremonyUnavailable),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                self.replay()

    def test_custom_readers_and_cache_limits_fall_back_to_full_validation(self):
        expected = self.replay()
        for change in (
            patch.object(self.store, "_ordinary_reader", return_value=False),
            patch.object(ceremony_fold, "_MAX_ENTRY_BYTES", 1),
        ):
            with (
                change,
                patch.object(
                    ceremony_replay,
                    "replay_operation_event",
                    wraps=ceremony_replay.replay_operation_event,
                ) as replay,
            ):
                self.assertEqual(self.replay(), expected)
                self.assertGreater(replay.call_count, 0)


class CurrentCeremonyFixture(refresh_fixture.fixture.OAuthDiscoveryScenario):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh

    def _state(self, journal=None):
        reducer, facts = journal if journal is not None else self._replay()
        return reducer.state(), {event.id: event for event in facts}

    def _replay(self):
        with closing(connect_existing_database(database_path(self.home))) as db:
            store = SQLiteAuthorizationCeremonyStore(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=refresh_fixture.fixture.forbidden,
                require_presenter_decision=refresh_fixture.fixture.forbidden,
                require_coordinator_start=refresh_fixture.fixture.forbidden,
            )
            with store._snapshot():
                snapshot = store.get_for_connection(
                    self.connection.connection_id,
                    "connection.authorization.oauth.authorization_code_pkce.v1",
                )
                reducer = CeremonyReducer(
                    snapshot.authorization_id, rules=store, dependencies=store
                )
                facts = store._facts(snapshot.authorization_id)
                for event in facts:
                    reducer.apply(event)
                self.assertEqual(reducer.finish(), snapshot)
                return reducer, facts

    def _rotate(self, previous, vault, token, *, expires_in=3600, **extra):
        reply = {"access_token": token, "token_type": "Bearer", "expires_in": expires_in, **extra}
        with self.network((reply,)):
            return self.refresh(previous, vault)

    def _refresh_ready(self):
        self._rotate(*self.initial(), "current.projection.fixture")
        return self._state()

    @classmethod
    def _seed_journal(cls, token):
        with ExitStack() as cleanup:
            seed = cls()
            seed.addCleanup = cleanup.callback
            CurrentCeremonyFixture.setUp(seed)
            previous, vault = seed.initial()
            signed_in = seed._replay()
            seed._rotate(previous, vault, token)
            return seed.connection, signed_in, seed._replay()

    def _database(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with closing(connect_existing_database(database_path(self.home))) as source:
            source.backup(db)
        db.row_factory = sqlite3.Row
        return db

    def _load(self, db, **selectors):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
            load,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row

        calls = []

        def read(statement, parameters, maximum):
            calls.append(statement)
            return tuple(dict(row) for row in db.execute(statement, parameters).fetchmany(maximum))

        result = load(**selectors, read=read, event=event_from_row, bind=lambda name: ":" + name)
        self.assertEqual(len(calls), 1)
        return result


class AuthorizationRefreshFoldTests(CurrentCeremonyFixture, unittest.TestCase):
    pass


class CeremonyCurrentCodecTests(CurrentCeremonyFixture, unittest.TestCase):
    """Normalized rows remain exact projections of bounded canonical witnesses."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Copy containers for each check. Divergent refreshes use fresh journals.
        _, cls._signed_in, cls._refreshed = cls._seed_journal("current.codec.refresh.fixture")

    def _assert_decode_rejected(self, rows, events, authorization_id):
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            decode_state(rows, events, authorization_id=authorization_id)

    def test_entity_decode_rejects_forged_rows_envelopes_and_missing_local_ancestry(self):
        state, events = self._state(self._signed_in)
        rows = encode_state(state)
        authorization_id = state.authorization_event.payload["authorization_id"]
        event = state.operation_events[state.latest_operation_id]
        for field, value in (
            ("actor_id", "fixture.forged.actor"),
            ("source", "fixture.forged.source"),
        ):
            with self.subTest(field=field):
                changed = dict(events)
                changed[event.id] = replace(event, **{field: value})
                self._assert_decode_rejected(rows, changed, authorization_id)
        dispatch = next(
            value for value in events.values() if value.event_type.endswith("effect.dispatched")
        )
        changed = dict(events)
        del changed[dispatch.id]
        self._assert_decode_rejected(rows, changed, authorization_id)
        for table, field, value in (
            (schema.CUSTODY, "state_revision", 99),
            (schema.OPERATION, "latest_event_id", state.authorization_event.id),
            (schema.APPROVAL, "selection_id", str(uuid4())),
            (schema.APPROVAL, "registration_id", str(uuid4())),
        ):
            with self.subTest(table=table, field=field):
                key = next(iter(rows[table]))
                changed = dict(rows)
                changed[table] = dict(rows[table])
                changed[table][key] = dict(rows[table][key]) | {field: value}
                self._assert_decode_rejected(changed, events, authorization_id)

    def test_validation_order_follows_events_even_when_rows_arrive_reversed(self):
        state, events = self._state(self._refreshed)
        rows = encode_state(state)
        self.assertEqual(len(rows[schema.VALIDATION]), 2)
        rows[schema.VALIDATION] = dict(reversed(rows[schema.VALIDATION].items()))
        auth = state.authorization_event.payload["authorization_id"]
        decoded = decode_state(rows, events, authorization_id=auth)
        self.assertEqual(tuple(decoded.publications[0]), tuple(state.publications[0]))

    def test_refresh_quarantine_and_unknown_outcome_keep_exact_evidence(self):
        previous, vault = self.initial()
        with self.network(({"access_token": "incomplete.rotation.codec.fixture"},)):
            self.refresh(previous, vault)
        state, events = self._state()
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        decoded = decode_state(rows, events, authorization_id=auth)
        self.assertTrue(decoded.lease.unresolved)
        self.assertEqual(decoded.publications[1], state.publications[1])
        key = state.latest_operation_id
        event = state.quarantine_events[key]
        changed = dict(events)
        changed[event.id] = replace(
            event, payload=dict(event.payload) | {"invocation_digest": "f" * 64}
        )
        self._assert_decode_rejected(rows, changed, auth)

    def test_refresh_scope_change_keeps_the_existing_pointer(self):
        previous, vault = self.initial()
        self._rotate(previous, vault, "reduced.codec.fixture", scope="")
        state, events = self._state()
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        decoded = decode_state(rows, events, authorization_id=auth)
        self.assertEqual(decoded.lifecycle.state, "action_required")
        self.assertEqual(decoded.publications[3], previous.pointer)

    def test_boolean_cannot_impersonate_a_native_integer_coordinate(self):
        state, events = self._state(self._signed_in)
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        self.assertEqual(rows[schema.HEAD][auth]["lease_generation"], 1)
        changed = dict(rows)
        changed[schema.HEAD] = {auth: dict(rows[schema.HEAD][auth]) | {"lease_generation": True}}
        self._assert_decode_rejected(changed, events, auth)


class CeremonyCurrentAcquisitionTests(CurrentCeremonyFixture, unittest.TestCase):
    """Bounded actual SQL over disposable canonical and projected rows."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Prepare one real journal. Only the private in-memory copies are mutated.
        cls.connection, _, _ = cls._seed_journal("current.projection.fixture")

    def setUp(self):
        self.state, self.events = self._state()
        self.db = self._database()

    def test_incomplete_marker_and_stale_head_fail_closed(self):
        state, db = self.state, self.db
        auth = state.authorization_event.payload["authorization_id"]
        db.execute("UPDATE oauth_ceremony_projection_state SET complete=0")
        for requested in (auth, str(uuid4())):
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self._load(db, authorization_id=requested)
        db.execute("UPDATE oauth_ceremony_projection_state SET complete=1")
        db.execute(
            "UPDATE oauth_ceremony_heads SET last_event_id=?", (state.authorization_event.id,)
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self._load(db, authorization_id=auth)


class CurrentCeremonyExpectationTests(unittest.TestCase):
    def facts(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
            AuthorizationCurrentFacts,
        )
        from branespace.kernel.domain.external_authorizations.operations import (
            ExternalAuthorizationLease,
            ExternalAuthorizationState,
        )

        operation = SimpleNamespace(record=SimpleNamespace(payload={"operation_id": uid(3)}))
        custody = SimpleNamespace(record={"generation": 3})
        state = SimpleNamespace(
            lifecycle=ExternalAuthorizationState(),
            lease=ExternalAuthorizationLease(),
            operations={uid(3): operation},
            approvals={uid(4): "current approval"},
            effects=({}, {}),
            custody=({uid(5): custody}, {}),
            callbacks={},
            publications=({}, {}, None, None, None, 0, 0, None),
            disconnects=({}, {}),
            initial_operation_id=uid(1),
            latest_operation_id=uid(3),
            binding_operation_id=None,
            maximum_generation=3,
            current_custody_id=None,
            previous_event=SimpleNamespace(id=uid(9), sequence=9),
            preparations={},
        )
        return AuthorizationCurrentFacts.from_state(uid(2), state)

    def test_legacy_full_snapshot_compares_selected_evidence_without_becoming_current_facts(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            require_expected_current,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
            AuthorizationCeremonySnapshot,
        )

        current = self.facts()
        initial = SimpleNamespace(record=SimpleNamespace(payload={"operation_id": uid(1)}))
        historical = AuthorizationCeremonySnapshot(
            current.authorization_id,
            current.lifecycle,
            current.lease,
            (initial, *current.operations),
            ("old approval", *current.approvals),
            custody=(SimpleNamespace(record={"generation": 1}), *current.custody),
        )
        self.assertNotIsInstance(current, AuthorizationCeremonySnapshot)
        require_expected_current(current, historical)
        with self.assertRaises(AuthorizationCeremonyConflict):
            require_expected_current(current, replace(historical, approvals=("old approval",)))
