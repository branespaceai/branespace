"""Wire-free controls for selected MySQL writer structural-profile ownership."""

import re
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pymysql

from branespace.data_layer.mysql.database import change_tracking, migrations, schema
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
    def test_initialization_recognizes_only_the_declared_tables_and_views(self):
        def inventory(name, kind):
            with patch.object(schema, "rows", return_value=[{"name": name, "kind": kind}]):
                return schema._tables(object())

        view = "relevance_vector_members"
        self.assertEqual(inventory("events", "BASE TABLE"), {"events"})
        self.assertEqual(inventory(view, "VIEW"), {view})
        for name, kind in (
            (view, "BASE TABLE"),
            ("events", "VIEW"),
            ("foreign_view", "VIEW"),
            ("core_trigger_inventory", "BASE TABLE"),
            ("core_initialization_intent", "VIEW"),
            ("core_schema_migrations", "VIEW"),
            ("relevance_message_vectors", "BASE TABLE"),
            ("vector_contract_cutover_guard", "BASE TABLE"),
        ):
            with self.subTest(name=name, kind=kind), self.assertRaises(CoreStorageUnavailable):
                inventory(name, kind)

    def test_initialization_requires_the_claimed_vector_inventory_at_each_receipt(self):
        plan = migrations.load_migrations()
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        claim = identity.to_payload() | {
            "profile": schema.PROOF_PROFILE,
            "initial_migration_count": len(plan),
            "migration_checksum": migrations.manifest_digest(plan),
        }
        receipts = []
        catalog = {
            "core_initialization_intent": "BASE TABLE",
            "core_schema_migrations": "BASE TABLE",
        }

        def resume(objects):
            inventory = [{"name": name, "kind": kind} for name, kind in objects.items()]
            with (
                patch.object(schema, "rows", side_effect=(inventory, (claim,))),
                patch.object(migrations, "rows", return_value=receipts),
                patch.object(schema, "execute", side_effect=AssertionError("unexpected write")),
            ):
                schema._claim(object(), identity, plan)

        # Derive the boundaries from the packaged statements independently of the adapter.
        transitions = 0
        names = schema._VECTOR_VIEWS | {"vector_contract_cutover_guard"}
        for item in plan:
            change = re.search(
                r"^(CREATE TABLE|DROP TABLE|CREATE SQL SECURITY INVOKER VIEW) (\w+)\b",
                item.source,
                re.MULTILINE,
            )
            receipt = dict(
                version=item.version, name=item.name, checksum=item.checksum, outcome="applied"
            )
            if not change or change[2] not in names:
                receipts.append(receipt)
                continue
            with self.subTest(version=item.version):
                transitions += 1
                before = catalog.copy()
                if change[1] == "DROP TABLE":
                    del catalog[change[2]]
                else:
                    catalog[change[2]] = "VIEW" if change[1].endswith("VIEW") else "BASE TABLE"
                resume(before)
                with self.assertRaises(CoreStorageUnavailable):
                    resume(catalog)
                receipts.append(receipt | {"outcome": "started"})
                with self.assertRaises(CoreStorageUnavailable):
                    resume(before)
                with self.assertRaises(CoreStorageUnavailable):
                    resume(catalog)
                receipts[-1] = receipt
                resume(catalog)
                with self.assertRaises(CoreStorageUnavailable):
                    resume(before)
                with (
                    patch.dict(claim, store_id=str(uuid4())),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    resume(catalog)
                with (
                    patch.dict(receipts[0], checksum="x" * 64),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    resume(catalog)
        self.assertEqual(transitions, 15)
        resume(catalog)
        for extra in ("relevance_message_vectors", "vector_contract_cutover_guard", "foreign"):
            with self.subTest(extra=extra), self.assertRaises(CoreStorageUnavailable):
                resume(catalog | {extra: "BASE TABLE"})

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

    def test_failed_physical_audit_never_yields_a_borrower(self):
        self.audit.side_effect, self.audit.return_value = None, None
        with self.assertRaises(CoreStorageUnavailable), self.resources.session():
            self.fail("An unaudited physical transport was exposed")
        self.assertEqual(self.resources._clock_profiles, {})
        self.assertEqual(self.resources._owner.state().owned, 0)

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

    def test_native_context_changed_before_profile_use_is_rejected(self):
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            changed = replace(scope.native_observation, context=("other", "p", "NONE"))
            self.assertIsNone(unit._writer_mutation_profile(changed))
        self.query.assert_not_called()
        self.audit.assert_called_once()
