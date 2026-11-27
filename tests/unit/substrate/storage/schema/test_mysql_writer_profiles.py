"""Wire-free controls for selected MySQL writer structural-profile ownership."""

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pymysql

from branespace.data_layer.mysql.database import change_tracking
from branespace.data_layer.mysql.database.connection import MySQLDestination
from branespace.data_layer.mysql.transactions import connections, unit_of_work
from branespace.data_layer.mysql.transactions.observations import NativeObservation
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def schema_head():
    return dict(
        singleton=1,
        format_version=1,
        revision=1,
        complete=1,
        store_id="fixture-store",
        initialization_event_id="fixture-initialization",
        source_event_id="fixture-source",
        migration_digest="a" * 64,
        migration_count=1,
        terminal_version="fixture-version",
        terminal_checksum="b" * 64,
    )


def dependency_record(
    head=None, *, context=("core", "runtime@localhost", "NONE"), revision=1, phase="ready"
):
    return dict(
        schema_head() if head is None else head,
        profile_database=context[0],
        profile_principal=context[1],
        profile_roles=context[2],
        profile_namespace_revision=revision,
        profile_namespace_phase=phase,
    )


class MySQLWriterDependencyTests(unittest.TestCase):
    def read(self, records):
        with patch.object(change_tracking, "rows", return_value=records) as query:
            result = change_tracking.writer_profile_dependencies(object())
        query.assert_called_once()
        return result

    def test_complete_head_and_native_context_are_detached_from_the_returned_record(self):
        record = dependency_record()
        result = self.read((record,))
        self.assertEqual(result, (schema_head(), ("core", "runtime@localhost", "NONE"), 1))
        self.assertIn("profile_namespace_phase", record)
        record["revision"] = 2
        self.assertEqual(result[0]["revision"], 1)
        self.assertEqual(self.read((dependency_record(revision=None, phase=None),))[2], None)

    def test_missing_ambiguous_or_malformed_protected_head_raises(self):
        missing = dependency_record()
        del missing["profile_roles"]
        for records in (
            (),
            (dependency_record(),) * 2,
            (missing,),
            (dict(dependency_record(), extra="unrecognized"),),
            (dict(dependency_record(), singleton=True),),
            (dict(dependency_record(), revision=True),),
        ):
            with self.subTest(records=len(records)), self.assertRaises(CoreStorageUnavailable):
                self.read(records)

    def test_draining_incomplete_and_invalid_namespace_or_roles_never_select_a_profile(self):
        for values in (
            {"phase": "draining"},
            {"phase": "migrating"},
            {"phase": "recovering"},
            {"phase": None},
            {"revision": None},
            {"revision": True},
            {"revision": 0},
            {"revision": 2**63},
            {"context": ("core", "runtime@localhost", "role")},
            {"context": ("core", "", "NONE")},
            {"head": dict(schema_head(), complete=0)},
        ):
            with self.subTest(values=values):
                self.assertIsNone(self.read((dependency_record(**values),)))


class MySQLSelectedWriterProfileTests(unittest.TestCase):
    """Physical profile custody, with native I/O replaced by explicit fixtures."""

    def setUp(self):
        from branespace.data_layer.common.transactions.schema_current import (
            maintenance as schema_maintenance,
        )
        from branespace.data_layer.mysql.database import locks

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        revision = CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest)
        self.destination = MySQLDestination(
            "127.0.0.1", 3306, "core", "runtime", lambda: "disposable", local_tcp=True
        )
        self.context = ("core", "runtime@localhost", "NONE")
        self.head, self.native, self.opened = schema_head(), None, []

        @contextmanager
        def open_handle(*args, **kwargs):
            self.native = pymysql.Connection(defer_connect=True)
            self.native.server_status = 2
            self.opened.append(self.native)
            yield self.native

        self.enterContext(patch.object(connections, "open_connection", open_handle))
        self.enterContext(patch.object(connections, "resolve_runtime_binding", return_value=1))
        self.enterContext(
            patch.object(locks, "session_lock", side_effect=lambda *a, **k: nullcontext())
        )
        self.head_reads = self.enterContext(
            patch.object(schema_maintenance, "_head", side_effect=lambda *_: dict(self.head))
        )
        self.reset = self.enterContext(patch.object(connections, "reset_runtime_connection"))
        self.audit = Mock(
            side_effect=lambda _: change_tracking.MutationProfile(
                self.context, 1, "c" * 64, "d" * 64, "e" * 64
            )
        )
        self.enterContext(patch.object(connections, "capture_mutation_profile", self.audit))
        self.enterContext(patch.object(unit_of_work, "capture_mutation_profile", self.audit))
        self.enterContext(
            patch.object(
                unit_of_work,
                "_WRITER_PROFILE_READERS",
                (self.audit, unit_of_work.writer_profile_dependencies),
            )
        )
        self.query = self.enterContext(
            patch.object(
                change_tracking,
                "rows",
                side_effect=AssertionError(
                    "A selected prompt must not read structural dependencies"
                ),
            )
        )
        self.resources = connections.MySQLRuntimeConnections(
            self.destination,
            expected_revision=revision,
            expected_history=CoreHistoryAdmission(identity, identity.history_id),
        )
        self.addCleanup(self.resources.close)

    @contextmanager
    def writer(self, unit):
        self.native.server_status = 3
        scope = unit_of_work._MySQLScope(unit)
        scope.native_observation = NativeObservation(
            (1, "fixture", (0,)), (0, (0,)), False, "REPEATABLE-READ", self.context
        )
        unit._scope = scope
        try:
            yield scope
        finally:
            unit._scope = None
            self.native.server_status = 2

    def acquire(self, unit, scope):
        return unit._writer_mutation_profile(scope.native_observation)

    def warm(self):
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            result = self.acquire(unit, scope)
            self.assertIsNotNone(result)
        return result

    def test_physical_open_audits_once_across_visits_and_distinct_writer_scopes(self):
        first = self.warm()
        with self.resources.session() as (_, unit):
            for _ in range(3):
                with self.writer(unit) as scope:
                    self.assertIs(self.acquire(unit, scope), first)
                    self.assertIs(self.acquire(unit, scope), first)
        self.assertEqual(len(self.opened), 1)
        self.audit.assert_called_once()
        self.head_reads.assert_called_once()
        self.query.assert_not_called()

    def test_alternate_clock_callers_use_only_exact_selected_physical_profile(self):
        with self.resources.session() as (connection, _unit):
            from branespace.data_layer.mysql.transactions.observations import (
                NativeCustodyObservations,
            )

            observation_key = NativeCustodyObservations._key(connection)
            self.assertIsNotNone(observation_key)
            self.assertIs(
                change_tracking.capture_mutation_profile(connection),
                self.resources.clock_profile(connection),
            )
            self.assertTrue(change_tracking.change_tracking_eligible(connection))
            self.assertEqual(NativeCustodyObservations._key(connection), observation_key)
            self.resources.changes.invalidate_structure()
            with self.assertRaises(TransactionScopeError):
                change_tracking.change_tracking_eligible(connection)
        self.audit.assert_called_once()
        self.query.assert_not_called()

    def test_fixed_currentness_uses_context_and_postrollback_revision_without_full_head(self):
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.data_layer.mysql.transactions import fixed_reads

        snapshot_active, statements = False, []

        @contextmanager
        def snapshot(_unit):
            nonlocal snapshot_active
            snapshot_active = True
            try:
                yield
            finally:
                snapshot_active = False

        def read(_connection, sql):
            statements.append(sql)
            result = dict(
                zip(
                    ("profile_database", "profile_principal", "profile_roles"),
                    self.context,
                    strict=True,
                )
            )
            if "core_schema_current" in sql:
                self.assertFalse(snapshot_active)
                result |= {"revision": 1, "complete": 1}
            else:
                self.assertTrue(snapshot_active)
            return (result,)

        with self.resources.session() as (connection, unit):
            session = SimpleNamespace(_connection=connection, transactions=unit)
            with (
                patch.object(fixed_reads, "_snapshot", snapshot),
                patch.object(fixed_reads, "rows", side_effect=read),
                patch.object(
                    fixed_reads,
                    "_profile_observation",
                    side_effect=AssertionError("Selected fixed read repeated full schema head"),
                ),
                patch.object(
                    fact_readers, "_current_clock", return_value=("admitted", "clock")
                ) as clock,
            ):
                components = object()
                with fixed_reads.currentness_snapshot(session, components) as result:
                    self.assertEqual(result[:2], ("admitted", "clock"))
                clock.assert_called_once_with(session, components, eligible=True)
        self.assertEqual(len(statements), 2)
        self.assertTrue(all("core_schema_current.*" not in sql for sql in statements))
        self.audit.assert_called_once()

    def test_fixed_read_rejects_foreign_maintenance_after_rollback(self):
        from branespace.data_layer.mysql.transactions import fixed_reads

        context = dict(
            zip(
                ("profile_database", "profile_principal", "profile_roles"),
                self.context,
                strict=True,
            )
        )
        with self.resources.session() as (connection, unit):
            session = SimpleNamespace(_connection=connection, transactions=unit)
            with (
                patch.object(fixed_reads, "_snapshot", side_effect=lambda _: nullcontext()),
                patch.object(
                    fixed_reads,
                    "rows",
                    side_effect=((context,), (context | {"revision": 2, "complete": 1},)),
                ),
                self.assertRaises(TransactionScopeError),
                fixed_reads.read_boundary(session),
            ):
                pass
            self.assertTrue(connection.discarded)

    def test_fixed_read_rejects_native_context_change_before_body(self):
        from branespace.data_layer.mysql.transactions import fixed_reads

        with self.resources.session() as (connection, unit):
            session = SimpleNamespace(_connection=connection, transactions=unit)
            with (
                patch.object(fixed_reads, "_snapshot", side_effect=lambda _: nullcontext()),
                patch.object(
                    fixed_reads,
                    "rows",
                    return_value=(
                        {
                            "profile_database": "other",
                            "profile_principal": self.context[1],
                            "profile_roles": self.context[2],
                        },
                    ),
                ),
                self.assertRaises(TransactionScopeError),
                fixed_reads.read_boundary(session),
            ):
                self.fail("Changed native context reached fixed-read body")

    def test_other_physical_transport_gets_its_own_audit(self):
        first = self.warm()
        with self.resources.session(readonly=True) as (connection, _unit):
            second = self.resources.clock_profile(connection)
            self.assertEqual(second, first)
            self.assertIsNot(second, first)
        self.assertEqual(len(self.opened), 2)
        self.assertEqual(self.audit.call_count, 2)

    def test_own_maintenance_retires_idle_transport_and_reaudits_new_open(self):
        first = self.warm()
        self.resources.changes.invalidate_structure()
        second = self.warm()
        self.assertIsNot(second, first)
        self.assertEqual(len(self.opened), 2)
        self.assertEqual(self.audit.call_count, 2)

    def test_active_profile_cannot_cross_own_maintenance_generation(self):
        with self.resources.session() as (connection, unit), self.writer(unit) as scope:
            self.assertIsNotNone(self.acquire(unit, scope))
            self.resources.changes.invalidate_structure()
            with self.assertRaises(TransactionScopeError):
                self.resources.clock_profile(connection)
            with self.assertRaises(TransactionScopeError):
                self.acquire(unit, scope)
        self.assertEqual(self.resources._clock_profiles, {})

    def test_failed_physical_audit_never_yields_a_borrower(self):
        self.audit.side_effect, self.audit.return_value = None, None
        with self.assertRaises(CoreStorageUnavailable), self.resources.session():
            self.fail("An unaudited physical transport was exposed")
        self.assertEqual(self.resources._clock_profiles, {})
        self.assertEqual(self.resources._owner.state().owned, 0)

    def test_foreign_core_maintenance_revision_discards_then_reaudits_physical_profile(self):
        with self.resources.session() as (connection, unit):
            unit._require_structure_revision(1)
            with self.assertRaises(TransactionScopeError):
                unit._require_structure_revision(2)
            self.assertTrue(connection.discarded)
        self.assertEqual(self.resources._clock_profiles, {})
        self.head["revision"] = 2
        with self.resources.session() as (_connection, unit):
            unit._require_structure_revision(2)
        self.assertEqual(self.audit.call_count, 2)

    def test_nonready_profile_permits_recovery_inspection_but_never_clock_reuse(self):
        self.head["complete"] = 0
        with self.resources.session() as (connection, unit):
            self.assertIsNone(self.resources.clock_profile(connection))
            self.assertIsNone(change_tracking.capture_mutation_profile(connection))
            self.assertFalse(change_tracking.change_tracking_eligible(connection))
            self.assertIsNone(unit._acquire_writer_profile(self.context))
            with self.assertRaises(TransactionScopeError):
                unit._require_structure_revision(2)
            self.assertTrue(connection.discarded)
        self.audit.assert_not_called()
        self.head.update(complete=1, revision=2)
        with self.resources.session() as (connection, unit):
            unit._require_structure_revision(2)
            self.assertIsNotNone(self.resources.clock_profile(connection))
        self.audit.assert_called_once()

    def test_replaced_selection_pin_cannot_reuse_the_physical_profile(self):
        self.warm()
        history = self.resources._history
        self.resources._history = replace(history, anchor_id=str(uuid4()), anchor_digest="f" * 64)
        with (
            self.assertRaises(TransactionScopeError),
            self.resources.session() as (connection, _unit),
        ):
            self.resources.clock_profile(connection)
        self.assertEqual(self.resources._clock_profiles, {})

    def test_fresh_native_context_mismatch_cannot_use_captured_profile(self):
        self.warm()
        for current in (("core", "other@localhost", "NONE"), ("core", "runtime@localhost", "role")):
            with self.subTest(context=current), self.resources.session() as (_, unit):
                with self.writer(unit) as scope:
                    changed = replace(scope.native_observation, context=current)
                    self.assertIsNone(unit._writer_mutation_profile(changed))
                self.assertIsNone(unit._acquire_writer_profile(current))
        self.audit.assert_called_once()

    def test_original_scope_and_uncertainty_checks_precede_profile_use(self):
        self.warm()
        for changed in ("native_context_changed", "_uncertain", "_observation_retired"):
            with (
                self.subTest(changed=changed),
                self.resources.session() as (_, unit),
                self.writer(unit) as scope,
            ):
                if changed == "native_context_changed":
                    scope.native_context_changed = True
                    self.assertIsNone(self.acquire(unit, scope))
                else:
                    setattr(unit, changed, True)
                    with self.assertRaises(TransactionScopeError):
                        self.acquire(unit, scope)
                    setattr(unit, changed, False)
        self.audit.assert_called_once()
        self.query.assert_not_called()

    def test_foreign_owner_and_raw_handles_cannot_borrow_this_profile(self):
        self.warm()
        other = connections.MySQLRuntimeConnections(
            self.destination,
            expected_revision=self.resources._revision,
            expected_history=self.resources._history,
        )
        self.addCleanup(other.close)
        with self.resources.session() as (connection, _unit):
            with self.assertRaises(TransactionScopeError):
                other.clock_profile(connection)
            with self.assertRaises(TransactionScopeError):
                self.resources.clock_profile(self.native)

    def test_utility_owner_and_custom_uow_keep_full_audit_fallback(self):
        self.resources._revision = None
        self.warm()
        self.warm()
        self.assertEqual(self.audit.call_count, 2)
        self.head_reads.assert_not_called()
        self.assertEqual(self.resources._clock_profiles, {})

    def test_native_context_changed_before_profile_use_is_rejected(self):
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            changed = replace(scope.native_observation, context=("other", "p", "NONE"))
            self.assertIsNone(unit._writer_mutation_profile(changed))
        self.query.assert_not_called()
        self.audit.assert_called_once()
