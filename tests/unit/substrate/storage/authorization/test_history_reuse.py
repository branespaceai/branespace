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

from branespace.data_layer.authorization_journal.ceremony.history.ceremony_fold import (
    NativeReplayFold,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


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
                        transactions,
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
