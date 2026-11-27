"""All native journal adapters use the same conservative writer replay contract.

Native SQL/driver behavior is covered by the selected-storage integration suites;
these tests exercise adapter wiring, pristine proof and fallback without a server.
"""

import importlib
import importlib.util
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.common.authorization_journal.ceremony.history.ceremony_fold import (
    NativeReplayFold,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class CeremonyEntityRecordTests(unittest.TestCase):
    """Pure decoding may be reused; fresh rows, envelopes and graphs still win."""

    @classmethod
    def setUpClass(cls):
        from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal

        test_ceremony_journal.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            entity_records,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.codec import (
            encode_state,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.reducer import (
            CeremonyReducer,
        )
        from tests.contract.authorization.ceremonies.test_ceremony_records import uid
        from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal

        self.f = test_ceremony_journal.CeremonyJournalTests()
        self.f.root, self.f.base = self.root, self.base
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.prepare()
        self.auth = uid(2)
        self.memo = entity_records
        entity_records._entries.clear()
        self.addCleanup(entity_records._entries.clear)
        reducer = CeremonyReducer(self.auth, rules=self.f.store, dependencies=self.f.store)
        facts = self.f.store._facts(self.auth)
        for event in facts:
            reducer.apply(event)
        reducer.finish()
        self.rows = encode_state(reducer.state())
        self.events = {event.id: event for event in facts}

    def decode(self):
        return self.memo.decode_entities(self.rows, self.events, self.auth)

    def test_equal_fresh_inputs_skip_only_decoding_and_detach_every_result(self):
        import sys

        expected = self.decode()
        self.assertTrue(self.memo._entries)
        code = self.memo.decode.decode_entities.__code__
        calls = []
        previous = sys.getprofile()
        sys.setprofile(
            lambda frame, event, arg: (
                calls.append(1) if event == "call" and frame.f_code is code else None
            )
        )
        try:
            actual = self.decode()
        finally:
            sys.setprofile(previous)
        self.assertFalse(calls)
        self.assertEqual(actual, expected)
        approval = next(iter(actual["approvals"].values()))
        object.__setattr__(approval, "payload", {})
        actual["operations"].clear()
        self.assertEqual(self.decode(), expected)

    def test_every_event_column_and_nested_numeric_type_changes_the_key(self):
        from dataclasses import replace

        first = next(iter(self.events.values()))
        original = self.memo._key(self.rows, self.events, self.auth)
        for field, value in (
            ("sequence", first.sequence + 1),
            ("id", "different"),
            ("event_type", "different"),
            ("source", "different"),
            ("actor_id", "different"),
            ("created_at", "different"),
            ("payload", {"number": True}),
            ("payload", {"number": 1}),
            ("payload", {"number": 1.0}),
        ):
            with self.subTest(field=field, kind=type(value)):
                changed = self.events | {first.id: replace(first, **{field: value})}
                self.assertNotEqual(original, self.memo._key(self.rows, changed, self.auth))
        keys = [
            self.memo._key(
                self.rows,
                self.events | {first.id: replace(first, payload={"number": value})},
                self.auth,
            )
            for value in (True, 1, 1.0)
        ]
        self.assertEqual(len(set(keys)), 3)

    def test_changed_row_and_same_id_envelope_cannot_reuse_a_warm_parse(self):
        from dataclasses import replace

        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        expected = self.decode()
        row = next(iter(self.rows[schema.APPROVAL].values()))
        previous = row["state"]
        row["state"] = "approved"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()
        row["state"] = previous
        first = next(iter(self.events.values()))
        self.events[first.id] = replace(first, actor_id="changed.actor")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()
        self.events[first.id] = first
        self.assertEqual(self.decode(), expected)

    def test_missing_ancestry_and_changed_successor_require_their_exact_facts(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        expected = self.decode()
        key = next(iter(self.events))
        event = self.events.pop(key)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()
        self.events = {key: event, **self.events}
        self.assertEqual(self.decode(), expected)
        # A changed canonical successor is checked even with the same event ID.
        from dataclasses import replace

        approval = next(e for e in self.events.values() if "approval_record" in e.payload)
        payload = dict(approval.payload)
        payload["approval_record"] = dict(payload["approval_record"], state="approved")
        self.events[approval.id] = replace(approval, payload=payload)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()
        self.events[approval.id] = approval
        self.assertEqual(self.decode(), expected)

    def test_custom_decoder_and_supplied_mapping_keep_the_uncached_path(self):
        from collections import UserDict

        self.decode()
        with (
            patch.object(self.memo.decode, "decode_entities", side_effect=LookupError),
            self.assertRaises(LookupError),
        ):
            self.decode()
        self.assertIsNone(self.memo._key(UserDict(self.rows), self.events, self.auth))

    def test_capture_limits_fall_back_and_total_retention_stays_bounded(self):
        from dataclasses import replace

        expected = self.decode()
        self.memo._entries.clear()
        with patch.object(self.memo, "_MAX_ENTRY_BYTES", 1):
            self.assertEqual(self.decode(), expected)
        self.assertFalse(self.memo._entries)
        first = next(iter(self.events.values()))
        with patch.object(self.memo, "_MAX_ENTRIES", 2):
            for stamp in ("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", "2026-01-03T00:00:00Z"):
                self.events[first.id] = replace(first, created_at=stamp)
                self.decode()
            self.assertEqual(len(self.memo._entries), 2)
        with patch.object(self.memo, "_MAX_TOTAL_BYTES", 1):
            self.events[first.id] = first
            self.decode()
        self.assertFalse(self.memo._entries)

    def current(self):
        operation = next(iter(self.events.values())).payload["operation_record"]
        return self.f.store.get_current_for_connection(
            operation["connection_id"],
            operation["authorization_profile_id"],
        )

    def test_warm_entities_do_not_hide_fresh_graph_corruption(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        before = self.current()
        self.assertTrue(self.memo._entries)
        self.f.database.execute("SAVEPOINT graph_damage")
        try:
            self.f.database.execute("DELETE FROM relations")
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.current()
        finally:
            self.f.database.execute("ROLLBACK TO graph_damage")
            self.f.database.execute("RELEASE graph_damage")
        self.assertEqual(self.current(), before)

    def test_rolled_back_approval_cannot_supply_the_next_current_result(self):
        before = self.current()
        with self.f.transactions.transaction() as scope:
            self.f.database.execute("SAVEPOINT future_approval")
            try:
                self.f.store.decide(scope=scope, expected=self.f.approval, successor="approved")
                self.assertNotEqual(self.current(), before)
            finally:
                self.f.database.execute("ROLLBACK TO future_approval")
                self.f.database.execute("RELEASE future_approval")
            self.assertEqual(self.current(), before)


class NativeAuthorizationReadParityTests(unittest.TestCase):
    @contextmanager
    def fixture(self, engine, name, driver):
        if importlib.util.find_spec(driver) is None:
            self.skipTest(f"requires optional {driver} driver")
        from contextlib import ExitStack

        module = importlib.import_module(
            f"branespace.data_layer.{engine}.tools.authorization_ceremonies"
        )
        transactions = importlib.import_module(
            f"branespace.data_layer.{engine}.transactions.unit_of_work"
        )

        class Connection:
            autocommit = True
            server_status = 1
            info = SimpleNamespace(transaction_status=2)  # native INTRANS

            def get_autocommit(self):
                return True

            def cursor(self):
                class Cursor:
                    def execute(self, statement, *parameters):
                        if not statement.startswith("SELECT CURRENT_TRANSACTION_ID()"):
                            raise AssertionError(statement)
                        columns = (
                            "transaction_id",
                            "nesting",
                            "state",
                            "isolation",
                            "database_id",
                            "user_id",
                            "login_sid",
                            "namespace",
                        )
                        self.description = tuple((column,) for column in columns)

                    def fetchone(self):
                        return (changed["identity"], 1, 1, 2, 5, 2, b"runtime", "dbo")

                    def close(self):
                        pass

                return Cursor()

        database = Connection()
        manager = getattr(transactions, name + "UnitOfWork")(database)
        scope_name = "_PostgreSQLTransactionScope" if engine == "postgresql" else f"_{name}Scope"
        scope = getattr(transactions, scope_name)(manager)
        manager._scope = scope
        manager._write_generation = 1
        manager._admission_step = 10
        changed = {"step": 10, "eligible": True, "identity": 1}
        with ExitStack() as stack:
            stack.enter_context(patch.object(module, "Connection", Connection))
            if engine == "postgresql":
                scope.native_transaction_id = "1"
                stack.enter_context(
                    patch.object(
                        importlib.import_module(
                            "branespace.data_layer.postgresql.transactions.observations"
                        ),
                        "dml_observation",
                        side_effect=lambda _: {
                            "snapshot": "fixture",
                            "transaction_id": str(changed["identity"]),
                            "writes": changed["step"] - 10,
                            "tracking": True,
                            "dml_only": changed["eligible"],
                        },
                    )
                )
            elif engine == "mysql":
                from branespace.data_layer.mysql.database.change_tracking import MutationProfile
                from branespace.data_layer.mysql.transactions.observations import NativeObservation

                context = ("fixture", "runtime@%", "NONE")
                scope.native_observation = NativeObservation(
                    (1,), (10, ()), False, "REPEATABLE-READ", context
                )
                stack.enter_context(
                    patch.object(
                        manager._native_observations,
                        "observe",
                        side_effect=lambda _: NativeObservation(
                            (changed["identity"],),
                            (changed["step"], ()),
                            False,
                            "REPEATABLE-READ",
                            context if changed["eligible"] else ("other", "runtime@%", "NONE"),
                        ),
                    )
                )
                stack.enter_context(
                    patch.object(
                        transactions,
                        "capture_mutation_profile",
                        return_value=MutationProfile(context, None, "1" * 64, "2" * 64, "3" * 64),
                    )
                )
            else:
                stack.enter_context(
                    patch.object(manager, "_native_step", side_effect=lambda: changed["step"])
                )
                stack.enter_context(
                    patch.object(
                        transactions,
                        "change_tracking_eligible",
                        side_effect=lambda _: changed["eligible"],
                    )
                )
                if engine == "sqlserver":
                    scope.native_identity = (1, 1, 1, 2)
                    scope.native_context = (5, 2, b"runtime", "dbo")
                    stack.enter_context(
                        patch.object(
                            manager,
                            "_writer_change_tracking",
                            side_effect=lambda: changed["eligible"],
                        )
                    )
                    stack.enter_context(
                        patch.object(transactions, "in_transaction", return_value=True)
                    )
            store = getattr(module, name + "AuthorizationCeremonyStore")(
                database,
                transactions=manager,
                require_parents_current=Mock(),
                require_presenter_decision=Mock(),
                require_coordinator_start=Mock(),
            )
            replay = stack.enter_context(
                patch.object(
                    module,
                    "replay_ceremony",
                    side_effect=lambda *a, **k: ({"authorization": a[1]}, ()),
                )
            )
            yield store, scope, replay, changed

    def adapters(self):
        return (
            ("postgresql", "PostgreSQL", "psycopg"),
            ("mysql", "MySQL", "pymysql"),
            ("sqlserver", "SQLServer", "pyodbc"),
        )

    def test_pristine_reads_reuse_one_fold_and_never_cross_authorizations_or_scopes(self):
        for adapter in self.adapters():
            with (
                self.subTest(adapter=adapter[0]),
                self.fixture(*adapter) as (store, scope, replay, _),
            ):
                with store.coherent_reads(scope):
                    first = store._read("first")
                    self.assertEqual(store._read("first"), first)
                    store._read("second")
                    self.assertIsNot(store._read("first"), first)
                    self.assertEqual(replay.call_count, 2)
                self.assertFalse(store._transactions.observations._values)
                with store.coherent_reads(scope):
                    store._read("first")
                self.assertEqual(replay.call_count, 3)

    def test_dml_and_loss_of_proof_end_reuse_even_if_the_counter_is_restored(self):
        for adapter in self.adapters():
            for failure in ("step", "eligible"):
                with (
                    self.subTest(adapter=adapter[0], failure=failure),
                    self.fixture(*adapter) as (store, scope, replay, changed),
                    store.coherent_reads(scope),
                ):
                    original = store._read("first")
                    changed[failure] = 11 if failure == "step" else False
                    self.assertIsNot(store._read("first"), original)
                    changed.update(step=10, eligible=True)
                    self.assertIsNot(store._read("first"), original)
                    self.assertEqual(replay.call_count, 3)
                    self.assertTrue(store._transactions.observations._disabled)
                    self.assertFalse(store._transactions.observations._values)

    def test_replaced_native_transaction_cannot_return_a_cached_fold(self):
        for adapter in self.adapters():
            with (
                self.subTest(adapter=adapter[0]),
                self.fixture(*adapter) as (store, scope, replay, changed),
                store.coherent_reads(scope),
            ):
                store._read("first")
                changed["identity"] = 2
                with self.assertRaises(TransactionScopeError):
                    store._read("first")
                self.assertEqual(replay.call_count, 1)
                self.assertFalse(store._transactions.observations._values)

    def test_foreign_customized_or_observed_projection_owner_ends_reuse(self):
        for adapter in self.adapters():
            for change in ("foreign", "connection", "custom", "observed", "scope", "type"):
                with (
                    self.subTest(adapter=adapter[0], change=change),
                    self.fixture(*adapter) as (store, scope, replay, _),
                    store.coherent_reads(scope),
                ):
                    original = store._read("first")
                    projection = store._projection
                    if change == "foreign":
                        projection._journal = object()
                    elif change == "connection":
                        projection._read.__self__.connection = object()
                    elif change == "custom":
                        projection.observed_refresh_grant = Mock()
                    elif change == "observed":
                        projection._observed_phase = object()
                    elif change == "scope":
                        projection._scope = scope
                    else:
                        store._projection = object()
                    self.assertFalse(store._ordinary_reader())
                    self.assertIsNot(store._read("first"), original)
                    self.assertEqual(replay.call_count, 2)
                    self.assertTrue(store._transactions.observations._disabled)

    def test_repair_customization_and_scope_loss_cannot_return_a_cached_fold(self):
        for adapter in self.adapters():
            with (
                self.subTest(adapter=adapter[0]),
                self.fixture(*adapter) as (store, scope, replay, _),
            ):
                with store.coherent_reads(scope):
                    store._read("first")
                    self.assertIs(replay.call_args.kwargs["fold_factory"], NativeReplayFold)
                    store._read("first", repair=True)
                    self.assertIsNone(replay.call_args.kwargs["fold_factory"])
                    store._read("first")
                self.assertEqual(replay.call_count, 3)
                with patch.object(store._graph, "operation", Mock()), store.coherent_reads(scope):
                    self.assertIsNot(store._read("first"), store._read("first"))
                with store.coherent_reads(scope):
                    store._read("first")
                    scope.outcome = "rolled_back"
                    with self.assertRaises(TransactionScopeError):
                        store._read("first")
                    self.assertFalse(store._transactions.observations._values)


class MySQLMutationProfileGrantTests(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec("pymysql") is None:
            self.skipTest("requires optional pymysql driver")
        from branespace.data_layer.mysql.database import change_tracking
        from branespace.data_layer.mysql.database.connection import _VECTOR_VIEWS
        from branespace.data_layer.mysql.runtime import privileges

        self.module = change_tracking
        self.views = _VECTOR_VIEWS
        self.connection = object()
        self.grants = [({"SELECT", "INSERT"}, "`fixture`.`events`")]
        self.grants.extend(({"SELECT"}, f"`fixture`.`{view}`") for view in sorted(self.views))
        self.triggers = [
            dict(
                trigger_name=change_tracking._trigger("events", operation),
                table_name="events",
                operation=operation,
                timing="BEFORE",
                orientation="ROW",
                body=change_tracking._GUARD_BODY,
            )
            for operation in ("INSERT", "UPDATE", "DELETE")
        ]
        self.enterContext(
            patch.object(change_tracking, "_SUBSTRATE_TABLES", {"events", "mysql_storage_changes"})
        )
        self.enterContext(patch.object(privileges, "_grants", side_effect=lambda _: self.grants))
        self.enterContext(patch.object(change_tracking, "row", side_effect=self.row))
        self.enterContext(patch.object(change_tracking, "rows", side_effect=self.rows))

    def row(self, connection, statement):
        self.assertIs(connection, self.connection)
        if statement.startswith("SELECT DATABASE()"):
            return dict(db="fixture", principal="runtime@%", roles="NONE")
        self.assertIn("FROM managed_namespace_history", statement)
        return dict(revision=1, phase="ready")

    def rows(self, connection, statement):
        self.assertIs(connection, self.connection)
        if statement == "CALL core_trigger_inventory()":
            return self.triggers
        self.assertIn("FROM plugin_record_field_objects", statement)
        return []

    def test_admitted_vector_view_reads_preserve_the_writer_mutation_profile(self):
        profile = self.module.capture_mutation_profile(self.connection)
        self.assertIsInstance(profile, self.module.MutationProfile)
        self.assertEqual(profile.context, ("fixture", "runtime@%", "NONE"))

    def test_vector_views_cannot_admit_mutation_or_unrelated_object_grants(self):
        for view in self.views:
            for privilege in ("INSERT", "UPDATE", "DELETE", "EXECUTE", "ALTER", "DROP"):
                with self.subTest(view=view, privilege=privilege):
                    self.grants.append(({privilege}, f"`fixture`.`{view}`"))
                    try:
                        self.assertIsNone(self.module.capture_mutation_profile(self.connection))
                    finally:
                        self.grants.pop()
        for target in ("`fixture`.`unrelated_view`", "`foreign`.`relevance_vector_members`"):
            with self.subTest(target=target):
                self.grants.append(({"SELECT"}, target))
                try:
                    self.assertIsNone(self.module.capture_mutation_profile(self.connection))
                finally:
                    self.grants.pop()

    def test_vector_view_reads_still_require_exact_base_table_mutation_guards(self):
        self.triggers.pop()
        self.assertIsNone(self.module.capture_mutation_profile(self.connection))
