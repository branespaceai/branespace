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
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import uid
from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal as fixture
from tests.integration.extensions.authorization.lifecycle import test_refresh as refresh_fixture
from tests.integration.extensions.authorization.lifecycle.test_ceremony_read_memo import (
    _first_array,
)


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

    def test_reducer_resumes_internal_prefix_without_storage_reads(self):
        expected = self.replay(cached=False)
        facts = self.store._facts(uid(2))
        self.assertEqual(len(facts), 3)
        operation_id = facts[0].payload["operation_id"]

        def forbidden(*args, **kwargs):
            self.fail("The prepared-operation reducer requested unrelated evidence")

        witnesses = SimpleNamespace(
            _reservation=lambda key: facts[0] if key == operation_id else None,
            _require_single_identity=lambda operation: None,
            _effect_reservation_ids=forbidden,
            _require_refresh_grant=forbidden,
        )
        reducer = CeremonyReducer(uid(2), rules=self.store, dependencies=witnesses)
        statements = []
        self.f.database.set_trace_callback(statements.append)
        try:
            reducer.apply(facts[0])
            prefix = reducer.state()
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                reducer.finish()
            resumed = CeremonyReducer(
                uid(2), rules=self.store, dependencies=witnesses, state=prefix
            )
            for event in facts[1:]:
                resumed.apply(event)
            self.assertEqual(resumed.finish(), expected)
            self.assertEqual(prefix.operations[operation_id].state.stage, "reserved")
            self.assertFalse(prefix.approvals)
            self.assertFalse(prefix.approval_events)
            final = resumed.state()
            self.assertEqual(final.initial_operation_id, operation_id)
            self.assertEqual(final.latest_operation_id, operation_id)
            self.assertEqual(final.operation_events[operation_id], facts[-1])
            self.assertEqual(final.previous_event, facts[-1])
            self.assertEqual(tuple(final.approval_events.values()), (facts[1],))
        finally:
            self.f.database.set_trace_callback(None)
        self.assertFalse(statements)

    def test_reducer_rejects_foreign_disconnect_before_transition(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
            REQUESTED,
        )

        reducer = CeremonyReducer(uid(2), rules=self.store, dependencies=self.store)
        event = replace(
            self.store._facts(uid(2))[0],
            event_type=REQUESTED,
            payload={"authorization_id": str(uuid4())},
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            reducer.apply(event)
        self.assertIsNone(reducer.last_event)
        self.assertFalse(reducer.disconnects.items)

    def test_unchanged_prefix_reuses_only_folding_and_returns_detached_records(self):
        expected = self.replay()
        self.assertTrue(ceremony_fold._entries)
        with (
            patch.object(
                ceremony_replay,
                "replay_approval_event",
                wraps=ceremony_replay.replay_approval_event,
            ) as approval,
            patch.object(
                self.store._graph, "operation", wraps=self.store._graph.operation
            ) as graph,
        ):
            actual = self.replay()
        approval.assert_not_called()
        graph.assert_called()
        self.assertEqual(actual, expected)
        self.assertIsNot(actual.approvals[0], expected.approvals[0])
        object.__setattr__(actual.approvals[0], "payload", {})
        self.assertEqual(self.replay(), expected)

    def test_append_folds_only_the_new_fact_and_matches_complete_reconstruction(self):
        self.replay()
        self.f.decide()
        with (
            patch.object(
                ceremony_replay,
                "replay_operation_event",
                wraps=ceremony_replay.replay_operation_event,
            ) as operation,
            patch.object(
                ceremony_replay,
                "replay_approval_event",
                wraps=ceremony_replay.replay_approval_event,
            ) as approval,
        ):
            actual = self.replay()
        operation.assert_not_called()
        approval.assert_called_once()
        self.assertEqual(actual, self.replay(cached=False))

    def test_each_event_column_and_json_types_belong_to_the_prefix_witness(self):
        fact = self.store._facts(uid(2))[0]
        before = ceremony_fold._fact_witness((fact,))
        for field, value in (
            ("sequence", fact.sequence + 1),
            ("id", "changed"),
            ("event_type", "changed"),
            ("source", "changed"),
            ("actor_id", "changed"),
            ("created_at", "changed"),
            ("payload", {"value": False}),
            ("payload", {"value": 0}),
        ):
            with self.subTest(field=field, value=value):
                self.assertNotEqual(
                    before, ceremony_fold._fact_witness((replace(fact, **{field: value}),))
                )
        self.assertNotEqual(
            ceremony_fold._fact_witness((replace(fact, payload={"value": False}),)),
            ceremony_fold._fact_witness((replace(fact, payload={"value": 0}),)),
        )

    def test_graph_corruption_after_a_warm_read_is_still_rejected(self):
        self.replay()
        self.f.database.execute("SAVEPOINT corrupt")
        try:
            self.f.database.execute("DELETE FROM relations")
            with self.assertRaises((AuthorizationCeremonyUnavailable, ValueError)):
                self.replay()
        finally:
            self.f.database.execute("ROLLBACK TO corrupt")
            self.f.database.execute("RELEASE corrupt")
        self.assertEqual(self.replay(), self.replay(cached=False))

    def test_changed_canonical_history_is_rejected_after_a_warm_read(self):
        self.replay()
        self.f.database.execute("SAVEPOINT corrupt_history")
        try:
            self.f.database.execute("DROP TRIGGER events_no_update")
            self.f.database.execute(
                "UPDATE events SET actor_id=? WHERE id=?",
                ("unexpected.actor", self.store._facts(uid(2))[-1].id),
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.replay()
        finally:
            self.f.database.execute("ROLLBACK TO corrupt_history")
            self.f.database.execute("RELEASE corrupt_history")
        self.assertEqual(self.replay(), self.replay(cached=False))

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

    def _state(self):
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
                return reducer.state(), {event.id: event for event in facts}

    def _refresh_ready(self):
        previous, vault = self.initial()
        with self.network(
            (
                {
                    "access_token": "current.projection.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        ):
            self.refresh(previous, vault)
        return self._state()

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
    def test_reducer_keeps_publication_prefixes_private_and_exact_evidence(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
            BINDING_PUBLISHED,
            POINTER_PUBLISHED,
            AuthorizationPublicationConflict,
        )

        previous, vault = self.initial()
        with self.network(
            (
                {
                    "access_token": "projection.prefix.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        ):
            current = self.refresh(previous, vault)
        expected = self.inspect()
        self.assert_durable_current(current, history=expected)
        with closing(connect_existing_database(database_path(self.home))) as db:
            store = _RelationalJournal(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=refresh_fixture.fixture.forbidden,
                require_presenter_decision=refresh_fixture.fixture.forbidden,
                require_coordinator_start=refresh_fixture.fixture.forbidden,
            )
            with store._snapshot():
                reducer = CeremonyReducer(
                    expected.authorization_id, rules=store, dependencies=store
                )
                facts = store._facts(expected.authorization_id)
                checked = []
                for event in facts:
                    before = reducer.state()
                    reducer.apply(event)
                    if event.event_type in (BINDING_PUBLISHED, POINTER_PUBLISHED):
                        with self.assertRaises(AuthorizationPublicationConflict):
                            reducer.finish()
                        checked.append(event.event_type)
                    if event.event_type == BINDING_PUBLISHED:
                        self.assertIsNone(before.binding_event)
                        self.assertIsNone(before.publications[2])
                    reducer = CeremonyReducer(
                        expected.authorization_id,
                        rules=store,
                        dependencies=store,
                        state=reducer.state(),
                    )
                self.assertEqual(reducer.finish(), expected)
                state = reducer.state()
        self.assertEqual(checked, [BINDING_PUBLISHED, POINTER_PUBLISHED, POINTER_PUBLISHED])
        initial_id = expected.operations[0].record.payload["operation_id"]
        latest_id = expected.operations[-1].record.payload["operation_id"]
        self.assertEqual(state.initial_operation_id, initial_id)
        self.assertEqual(state.latest_operation_id, latest_id)
        self.assertEqual(state.binding_operation_id, initial_id)
        self.assertEqual(state.callback_events[initial_id].payload["to_stage"], "exchanging")
        self.assertEqual(state.operation_events[initial_id].payload["outcome"], "succeeded")
        self.assertEqual(state.pointer_event.payload["operation_id"], latest_id)
        initial_pointer = next(event for event in facts if event.event_type == POINTER_PUBLISHED)
        self.assertEqual(state.operation_prior_pointer_events[latest_id], initial_pointer)
        self.assertEqual(state.lifecycle_event, facts[-1])
        current = next(item for item in expected.custody if item.state.status == "current")
        self.assertEqual(state.current_custody_id, current.record["subject_id"])
        self.assertEqual(
            state.maximum_generation, max(item.record["generation"] for item in expected.custody)
        )
        self.assertEqual(
            state.maximum_generation_event.payload["generation"], state.maximum_generation
        )
        self.assertTrue(state.maximum_generation_event.event_type.endswith("custody.reserved"))

    def test_refresh_prefix_renews_external_grants_and_effect_identity_and_detaches_arrays(self):
        previous, vault = self.initial()
        with self.network(
            ({"access_token": "native.fold.fixture", "token_type": "Bearer", "expires_in": 3600},)
        ):
            current = self.refresh(previous, vault)
        expected = self.inspect()
        self.assert_durable_current(current, history=expected)
        self.assertEqual(expected.lifecycle.state, "ready")
        ceremony_fold._entries.clear()
        self.addCleanup(ceremony_fold._entries.clear)
        with closing(connect_existing_database(database_path(self.home))) as db:
            store = _RelationalJournal(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=refresh_fixture.fixture.forbidden,
                require_presenter_decision=refresh_fixture.fixture.forbidden,
                require_coordinator_start=refresh_fixture.fixture.forbidden,
            )

            def read():
                with store._snapshot():
                    return ceremony_replay.replay_ceremony(
                        store,
                        expected.authorization_id,
                        fold_factory=ceremony_fold.NativeReplayFold,
                    )[0]

            self.assertEqual(read(), expected)
            self.assertTrue(ceremony_fold._entries)
            with patch.object(
                ceremony_replay,
                "replay_approval_event",
                wraps=ceremony_replay.replay_approval_event,
            ) as approval:
                result = read()
            approval.assert_not_called()
            array = next(
                value
                for item in result.approvals
                if (value := _first_array(item.payload)) is not None
            )
            array._values = ("fixture.mutated.array",)
            self.assertNotEqual(result, expected)
            self.assertEqual(read(), expected)
            facts = store._facts(expected.authorization_id)
            for corruption in ("duplicate_effect", "historical_grant"):
                with self.subTest(corruption=corruption):
                    db.execute("SAVEPOINT external_dependency")
                    try:
                        if corruption == "duplicate_effect":
                            db.execute(
                                "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                                "SELECT ?, event_type, actor_id, source, "
                                "json_set(payload_json, '$.authorization_id', ?) FROM events "
                                "WHERE event_type=? AND json_extract(payload_json, '$.effect_id')=?",
                                (
                                    str(uuid4()),
                                    str(uuid4()),
                                    EFFECT_RESERVED_EVENT,
                                    expected.effects[-1].record.payload["effect_id"],
                                ),
                            )
                        else:
                            db.execute("DROP TRIGGER events_no_update")
                            changed = db.execute(
                                "UPDATE events SET source=? WHERE sequence=?",
                                (
                                    "fixture.forged.grant.source",
                                    expected.effects[-1].record.payload["grant_event_revision"],
                                ),
                            )
                            self.assertEqual(changed.rowcount, 1)
                        self.assertEqual(store._facts(expected.authorization_id), facts)
                        with self.assertRaises(
                            (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
                        ):
                            read()
                    finally:
                        db.execute("ROLLBACK TO external_dependency")
                        db.execute("RELEASE external_dependency")
                    self.assertEqual(read(), expected)


class CeremonyCurrentCodecTests(CurrentCeremonyFixture, unittest.TestCase):
    """Normalized rows remain exact projections of bounded canonical witnesses."""

    def _assert_decode_rejected(self, rows, events, authorization_id):
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            decode_state(rows, events, authorization_id=authorization_id)

    def test_sign_in_and_refresh_round_trip_keep_original_custody_reservations(self):
        previous, vault = self.initial()
        for phase in ("sign_in", "refresh"):
            with self.subTest(phase=phase):
                if phase == "refresh":
                    with self.network(
                        (
                            {
                                "access_token": "current.codec.refresh.fixture",
                                "token_type": "Bearer",
                                "expires_in": 3600,
                            },
                        )
                    ):
                        self.refresh(previous, vault)
                state, events = self._state()
                rows = encode_state(state)
                authorization_id = state.authorization_event.payload["authorization_id"]
                decoded = decode_state(rows, events, authorization_id=authorization_id)
                self.assertEqual(encode_state(decoded), rows)
                for name in (
                    "operations",
                    "approvals",
                    "effects",
                    "custody",
                    "callbacks",
                    "reservations",
                    "preparations",
                    "settlements",
                    "operation_events",
                    "approval_events",
                    "effect_events",
                    "custody_events",
                    "callback_events",
                    "operation_prior_pointer_events",
                ):
                    self.assertEqual(getattr(decoded, name), getattr(state, name), name)
        original = next(
            item
            for item in decoded.custody[0].values()
            if item.state.status == "superseded_unretired"
        )
        observation = decoded.custody_events[original.record["subject_id"]]
        self.assertNotEqual(original.record["operation_id"], observation.payload["operation_id"])
        self.assertEqual(observation.actor_id, "ai.branespace.core.connections")

    def test_current_head_references_and_incomplete_state_fail_closed(self):
        state, events = self._refresh_ready()
        rows = encode_state(state)
        authorization_id = state.authorization_event.payload["authorization_id"]
        head = rows[schema.HEAD][authorization_id]
        old_pointer = state.operation_prior_pointer_events[state.latest_operation_id]
        old_custody = next(
            key
            for key, item in state.custody[0].items()
            if item.state.status == "superseded_unretired"
        )
        changes = (
            ("pointer_event_id", old_pointer.id),
            ("binding_event_id", state.pointer_event.id),
            ("current_custody_id", old_custody),
            ("current_validation_digest", "f" * 64),
            ("complete", 0),
        )
        for field, value in changes:
            with self.subTest(field=field):
                changed = dict(rows)
                changed[schema.HEAD] = {authorization_id: dict(head) | {field: value}}
                self._assert_decode_rejected(changed, events, authorization_id)
        self.assertEqual(
            decode_state(rows, events, authorization_id=authorization_id).lease, state.lease
        )

    def test_entity_decode_rejects_forged_rows_envelopes_and_missing_local_ancestry(self):
        self.initial()
        state, events = self._state()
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

    def test_refresh_prior_pointer_matches_its_sealed_effect_and_original_bundle(self):
        state, events = self._refresh_ready()
        rows = encode_state(state)
        authorization_id = state.authorization_event.payload["authorization_id"]
        operation_id = state.latest_operation_id
        for field, value in (
            ("prior_pointer_event_id", state.pointer_event.id),
            ("prior_custody_id", state.current_custody_id),
        ):
            with self.subTest(field=field):
                changed = dict(rows)
                changed[schema.OPERATION] = dict(rows[schema.OPERATION])
                changed[schema.OPERATION][operation_id] = dict(
                    rows[schema.OPERATION][operation_id]
                ) | {field: value}
                self._assert_decode_rejected(changed, events, authorization_id)
        original = next(
            key
            for key, item in state.custody[0].items()
            if item.state.status == "superseded_unretired"
        )
        changed = dict(rows)
        changed[schema.CUSTODY] = dict(rows[schema.CUSTODY])
        changed[schema.CUSTODY][original] = dict(rows[schema.CUSTODY][original]) | {
            "operation_id": operation_id
        }
        self._assert_decode_rejected(changed, events, authorization_id)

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
        with self.network(
            (
                {
                    "access_token": "reduced.codec.fixture",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "",
                },
            )
        ):
            self.refresh(previous, vault)
        state, events = self._state()
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        decoded = decode_state(rows, events, authorization_id=auth)
        self.assertEqual(decoded.lifecycle.state, "action_required")
        self.assertEqual(decoded.publications[3], previous.pointer)

    def test_boolean_cannot_impersonate_a_native_integer_coordinate(self):
        self.initial()
        state, events = self._state()
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        self.assertEqual(rows[schema.HEAD][auth]["lease_generation"], 1)
        changed = dict(rows)
        changed[schema.HEAD] = {auth: dict(rows[schema.HEAD][auth]) | {"lease_generation": True}}
        self._assert_decode_rejected(changed, events, auth)

    def test_current_decode_does_not_replay_a_prior_refresh_operation(self):
        previous, vault = self.initial()
        for _ in range(2):
            with self.network(
                (
                    {
                        "access_token": "bounded.codec.fixture",
                        "token_type": "Bearer",
                        "expires_in": 110,
                    },
                )
            ):
                previous = self.refresh(previous, vault)
        state, events = self._state()
        rows = encode_state(state)
        auth = state.authorization_event.payload["authorization_id"]
        selected = {state.initial_operation_id, state.latest_operation_id}
        middle = next(key for key in state.operations if key not in selected)
        prior_custody = rows[schema.OPERATION][state.latest_operation_id]["prior_custody_id"]
        custody_ids = {
            state.current_custody_id,
            prior_custody,
            next(
                key
                for key, item in state.custody[0].items()
                if item.record["operation_id"] == state.binding_operation_id
                and item.record["bundle_kind"] == "credential"
            ),
        }
        for table in (
            schema.OPERATION,
            schema.APPROVAL,
            schema.EFFECT,
            schema.VALIDATION,
            schema.QUARANTINE,
        ):
            rows[table] = {
                key: row for key, row in rows[table].items() if row["operation_id"] in selected
            }
        rows[schema.CUSTODY] = {
            key: row for key, row in rows[schema.CUSTODY].items() if key in custody_ids
        }
        subjects = set().union(
            *(
                set(rows[table])
                for table in (schema.OPERATION, schema.APPROVAL, schema.EFFECT, schema.CUSTODY)
            )
        )
        exact_ids = {
            row[field]
            for table, entries in rows.items()
            for row in entries.values()
            for field in schema.EVENT_COLUMNS[table]
            if row[field] is not None
        }
        bounded = {
            key: event
            for key, event in events.items()
            if key in exact_ids or event.payload.get("subject_id") in subjects
        }
        actors = {event.payload["operation_id"] for event in bounded.values()}
        for operation_id in actors:
            event = state.reservations[operation_id]
            bounded[event.id] = event
        self.assertNotIn(state.operation_events[middle].id, bounded)
        decoded = decode_state(rows, bounded, authorization_id=auth)
        self.assertEqual(set(decoded.operations), selected)
        self.assertEqual(encode_state(decoded), rows)


class CeremonyCurrentAcquisitionTests(CurrentCeremonyFixture, unittest.TestCase):
    """Bounded actual SQL over disposable canonical and projected rows."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Prepare one real journal. Only the private in-memory copies are mutated.
        with ExitStack() as cleanup:
            seed = cls()
            seed.addCleanup = cleanup.callback
            CurrentCeremonyFixture.setUp(seed)
            seed._refresh_ready()
            cls.connection = seed.connection

    def setUp(self):
        self.state, self.events = self._state()
        self.db = self._database()

    def test_one_query_loads_current_witnesses_and_all_exact_root_selectors(self):
        state, db = self.state, self.db
        auth = state.authorization_event.payload["authorization_id"]
        head = encode_state(state)[schema.HEAD][auth]
        selected = (
            {"authorization_id": auth},
            {"operation_id": state.latest_operation_id},
            {
                "connection_id": head["connection_id"],
                "profile_id": head["authorization_profile_id"],
            },
            {"effect_id": next(reversed(state.effects[0]))},
            {"custody_id": state.current_custody_id},
        )
        for selector in selected:
            with self.subTest(selector=tuple(selector)):
                rows, facts, graph_facts = self._load(db, **selector)
                decoded = decode_state(rows, facts, authorization_id=auth)
                self.assertEqual(decoded.publications, state.publications)
                self.assertEqual(decoded.lease, state.lease)
                from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
                    CurrentCeremonyGraph,
                )

                def forbidden(*args):
                    self.fail("Supplied graph validation attempted database access")

                graph = CurrentCeremonyGraph(None, read=forbidden, bind=forbidden, dialect="sqlite")
                graph.validate(decoded, facts=graph_facts)
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    graph.validate(decoded, facts={**graph_facts, "relations": ()})

    def test_missing_projection_roots_cannot_hide_canonical_records(self):
        state, db = self.state, self.db
        auth = state.authorization_event.payload["authorization_id"]
        head = encode_state(state)[schema.HEAD][auth]
        cases = (
            (schema.HEAD, auth, {"authorization_id": auth}),
            (
                schema.HEAD,
                auth,
                {
                    "connection_id": head["connection_id"],
                    "profile_id": head["authorization_profile_id"],
                },
            ),
            (
                schema.OPERATION,
                state.latest_operation_id,
                {"operation_id": state.latest_operation_id},
            ),
            (
                schema.EFFECT,
                next(iter(state.effects[0])),
                {"effect_id": next(iter(state.effects[0]))},
            ),
            (schema.CUSTODY, state.current_custody_id, {"custody_id": state.current_custody_id}),
        )
        for table, key, selector in cases:
            with self.subTest(selector=tuple(selector)):
                db.execute("SAVEPOINT corruption")
                db.execute(f"DELETE FROM {table} WHERE {schema.PRIMARY_KEYS[table]}=?", (key,))
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    self._load(db, **selector)
                db.execute("ROLLBACK TO corruption")
                db.execute("RELEASE corruption")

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

    def test_unrelated_history_does_not_expand_current_result(self):
        import json

        state, db = self.state, self.db
        auth = state.authorization_event.payload["authorization_id"]
        before = self._load(db, authorization_id=auth)

        def work():
            steps = [0]

            def tick():
                steps[0] += 100
                return 0

            db.set_progress_handler(tick, 100)
            try:
                self.assertEqual(self._load(db, authorization_id=auth), before)
            finally:
                db.set_progress_handler(None, 0)
            return steps[0]

        before_steps = work()
        sequence = max(fact.sequence for fact in self.events.values())
        db.executemany(
            "INSERT INTO events(id,sequence,event_type,actor_id,source,payload_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (
                (
                    str(uuid4()),
                    sequence + number + 1,
                    "fixture.unrelated",
                    None,
                    "fixture",
                    json.dumps({"authorization_id": str(uuid4()), "subject_id": str(uuid4())}),
                    "fixture",
                )
                for number in range(1000)
            ),
        )
        for table in (schema.OPERATION, schema.APPROVAL, schema.EFFECT, schema.CUSTODY):
            sample = dict(db.execute(f"SELECT * FROM {table} LIMIT 1").fetchone())
            for _ in range(1000):
                row = {**sample, "authorization_id": str(uuid4()), "operation_id": str(uuid4())}
                row[schema.PRIMARY_KEYS[table]] = str(uuid4())
                db.execute(
                    f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                    tuple(row.values()),
                )
        after_steps = work()
        self.assertLessEqual(after_steps, before_steps * 1.25 + 1000, (before_steps, after_steps))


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

    def test_head_change_conflicts_even_when_lifecycle_and_pointer_are_unchanged(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            require_expected_current,
        )

        expected = self.facts()
        actual = replace(expected, last_event_id=uid(10), last_event_sequence=10)
        with self.assertRaises(AuthorizationCeremonyConflict):
            require_expected_current(actual, expected)

    def test_same_head_coordinate_does_not_accept_changed_expected_evidence(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            require_expected_current,
        )

        actual = self.facts()
        forged = replace(actual, approvals=("different approval",))
        with self.assertRaises(AuthorizationCeremonyConflict):
            require_expected_current(actual, forged)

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
