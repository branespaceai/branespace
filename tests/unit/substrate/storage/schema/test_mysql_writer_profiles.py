"""Wire-free controls for selected MySQL writer structural-profile ownership."""

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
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
    return dict(singleton=1, format_version=1, revision=1, complete=1,
        store_id="fixture-store", initialization_event_id="fixture-initialization",
        source_event_id="fixture-source", migration_digest="a" * 64,
        migration_count=1, terminal_version="fixture-version", terminal_checksum="b" * 64)


def dependency_record(head=None, *, context=("core", "runtime@localhost", "NONE"),
                      revision=1, phase="ready"):
    return dict(schema_head() if head is None else head,
        profile_database=context[0], profile_principal=context[1], profile_roles=context[2],
        profile_namespace_revision=revision, profile_namespace_phase=phase)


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
        for records in ((), (dependency_record(),) * 2, (missing,),
                (dict(dependency_record(), extra="unrecognized"),),
                (dict(dependency_record(), singleton=True),),
                (dict(dependency_record(), revision=True),)):
            with self.subTest(records=len(records)), self.assertRaises(CoreStorageUnavailable):
                self.read(records)

    def test_draining_incomplete_and_invalid_namespace_or_roles_never_select_a_profile(self):
        for values in (
            {"phase": "draining"}, {"phase": "migrating"}, {"phase": "recovering"},
            {"phase": None}, {"revision": None}, {"revision": True}, {"revision": 0},
            {"revision": 2**63}, {"context": ("core", "runtime@localhost", "role")},
            {"context": ("core", "", "NONE")}, {"head": dict(schema_head(), complete=0)},
        ):
            with self.subTest(values=values):
                self.assertIsNone(self.read((dependency_record(**values),)))


class MySQLSelectedWriterProfileTests(unittest.TestCase):
    """Real lease/native types; explicit fixture readers replace network I/O.

    Scope setup here is synthetic. Native writer exclusion, maintenance and
    namespace semantics are exercised separately by the root-owned fixture.
    """

    def setUp(self):
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        revision = CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest)
        self.destination = MySQLDestination("127.0.0.1", 3306, "core", "runtime",
            lambda: "disposable", local_tcp=True)
        self.context = ("core", "runtime@localhost", "NONE")
        self.head, self.namespace_revision, self.phase = schema_head(), 1, "ready"
        self.native = None

        @contextmanager
        def open_handle(*args, **kwargs):
            self.native = pymysql.Connection(defer_connect=True)
            self.native.server_status = 2
            yield self.native

        self.enterContext(patch.object(connections, "open_connection", open_handle))
        self.enterContext(patch.object(connections, "resolve_runtime_binding", return_value=1))
        self.reset = self.enterContext(patch.object(connections, "reset_runtime_connection"))
        self.resources = connections.MySQLRuntimeConnections(self.destination,
            expected_revision=revision,
            expected_history=CoreHistoryAdmission(identity, identity.history_id))
        self.addCleanup(self.resources.close)
        self.query = self.enterContext(patch.object(change_tracking, "rows",
            side_effect=lambda *_: (dependency_record(self.head, context=self.context,
                revision=self.namespace_revision, phase=self.phase),)))
        self.audit = self.enterContext(patch.object(unit_of_work, "capture_mutation_profile",
            side_effect=lambda _: change_tracking.MutationProfile(
                self.context, self.namespace_revision, "c" * 64, "d" * 64, "e" * 64)))
        # Production pins its readers at module import. The wire-free fixture
        # explicitly admits only these exact replacements, then tests mismatch.
        self.enterContext(patch.object(unit_of_work, "_WRITER_PROFILE_READERS",
            (self.audit, unit_of_work.writer_profile_dependencies)))

    @contextmanager
    def writer(self, unit):
        self.native.server_status = 3
        scope = unit_of_work._MySQLScope(unit)
        scope.native_observation = NativeObservation((1, "fixture", (0,)), (0, (0,)),
            False, "REPEATABLE-READ", self.context)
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
            profile = self.acquire(unit, scope)
            self.assertIsNotNone(profile)
        return profile

    def test_writer_audit_publishes_after_cleanup_and_next_writer_has_fresh_dependencies(self):
        with self.resources.session() as (_, unit):
            with self.writer(unit) as scope:
                profile = self.acquire(unit, scope)
                self.assertIs(self.acquire(unit, scope), profile)
                self.assertIsNone(self.resources._structural_profile)
                self.assertIsNotNone(unit._structural_profile_candidate)
            self.assertIsNone(self.resources._structural_profile)
        self.reset.assert_called_once()
        self.assertIs(self.resources._structural_profile_entry[1], profile)
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            self.assertIs(self.acquire(unit, scope), profile)
        self.assertEqual(self.query.call_count, 2)
        self.audit.assert_called_once()

    def test_another_writer_in_the_same_unsettled_lease_cannot_reuse_the_candidate(self):
        with self.resources.session() as (_, unit):
            with self.writer(unit) as first:
                profile = self.acquire(unit, first)
            with self.writer(unit) as second:
                other = self.acquire(unit, second)
                self.assertEqual(other, profile)
                self.assertIsNot(other, profile)
        self.assertEqual(self.audit.call_count, 2)

    def test_readonly_key_publication_preserves_only_the_exact_writer_payload(self):
        profile = self.warm()
        key = self.resources._structural_profile
        self.resources._structural_profile = key
        self.assertIs(self.resources._structural_profile_entry[1], profile)
        changed = (*key[:3], tuple(sorted(dict(self.head, revision=2).items())))
        self.resources._structural_profile = changed
        self.assertEqual(self.resources._structural_profile, changed)
        self.assertIsNone(self.resources._structural_profile_entry[1])
        self.resources._structural_profile = None
        self.assertIsNone(self.resources._structural_profile_entry)

    def test_equal_head_drain_refuses_and_changed_ready_namespace_reaudits(self):
        self.warm()
        original = self.resources._structural_profile
        self.phase = "draining"
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            self.assertIsNone(self.acquire(unit, scope))
            self.assertIsNone(unit._structural_profile_candidate)
        self.assertEqual(self.resources._structural_profile, original)
        self.audit.assert_called_once()
        self.phase, self.namespace_revision = "ready", 3
        self.warm()
        self.assertEqual(self.audit.call_count, 2)
        self.assertEqual(self.resources._structural_profile_entry[1].namespace_revision, 3)

    def test_changed_complete_generation_runs_full_audit(self):
        original = self.warm()
        self.head["revision"] += 1
        self.assertIsNot(self.warm(), original)
        self.assertEqual(self.audit.call_count, 2)
        self.head["complete"] = 0
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            self.assertIsNone(self.acquire(unit, scope))
        self.assertEqual(self.audit.call_count, 2)

    def test_selected_history_pin_is_part_of_the_retained_profile_key(self):
        identity = self.resources._revision.identity
        history = CoreHistoryAdmission(identity, identity.history_id)
        self.resources._history = history
        first = self.warm()
        self.assertIs(self.resources._structural_profile[1], history)
        self.assertIs(self.warm(), first)
        self.audit.assert_called_once()
        # Selection replacement normally constructs a new owner. An unequal
        # pin must still miss even if every protected database value is equal.
        replacement = self.resources._history = replace(history,
            anchor_id=str(uuid4()), anchor_digest="f" * 64)
        self.assertIsNot(self.warm(), first)
        self.assertIs(self.resources._structural_profile[1], replacement)
        self.assertEqual(self.audit.call_count, 2)

    def test_fresh_role_or_context_mismatch_never_uses_the_retained_audit(self):
        self.warm()
        for current in (("core", "other@localhost", "NONE"),
                        ("core", "runtime@localhost", "role")):
            with self.subTest(context=current), self.resources.session() as (_, unit):
                with self.writer(unit) as scope:
                    self.context = current
                    self.assertIsNone(self.acquire(unit, scope))
                    self.assertIsNone(unit._structural_profile_candidate)
                self.context = ("core", "runtime@localhost", "NONE")
        self.audit.assert_called_once()

    def test_original_scope_and_context_change_back_checks_precede_profile_selection(self):
        self.warm()
        for changed in ("native_context_changed", "_uncertain", "_observation_retired"):
            with (self.subTest(changed=changed), self.resources.session() as (_, unit),
                  self.writer(unit) as scope):
                if changed == "native_context_changed":
                    scope.native_context_changed = True
                    self.assertIsNone(self.acquire(unit, scope))
                else:
                    setattr(unit, changed, True)
                    with self.assertRaises(TransactionScopeError):
                        self.acquire(unit, scope)
                    setattr(unit, changed, False)
        self.assertEqual(self.query.call_count, 1)
        self.audit.assert_called_once()

    def test_missing_audit_or_dependency_disagreement_cannot_publish(self):
        for audit in (None, change_tracking.MutationProfile(self.context, 2, "c", "d", "e"),
                      change_tracking.MutationProfile(("other", "p", "NONE"), 1, "c", "d", "e")):
            with self.subTest(audit=audit), self.resources.session() as (_, unit):
                self.audit.side_effect, self.audit.return_value = None, audit
                with self.writer(unit) as scope:
                    self.assertIsNone(self.acquire(unit, scope))
                    self.assertIsNone(unit._structural_profile_candidate)
        self.assertIsNone(self.resources._structural_profile)

    def test_failed_fresh_read_does_not_retry_or_fall_back_to_the_full_audit(self):
        self.warm()
        failure = OSError("synthetic dependency failure")
        self.query.side_effect = failure
        with (self.assertRaises(OSError) as caught, self.resources.session() as (_, unit),
              self.writer(unit) as scope):
            self.acquire(unit, scope)
        self.assertIs(caught.exception, failure)
        self.audit.assert_called_once()
        self.assertEqual(self.query.call_count, 2)
        self.assertIsNone(self.resources._structural_profile)

    def test_raw_unselected_foreign_and_custom_paths_keep_the_full_audit(self):
        self.warm()
        for kind in ("raw", "unselected", "foreign", "utility", "custom", "reader", "exposed"):
            with self.subTest(kind=kind), self.resources.session() as (connection, unit):
                if kind == "raw":
                    unit = unit_of_work.MySQLUnitOfWork(self.native)
                elif kind == "unselected":
                    unit._structural_profile_owner = None
                elif kind == "foreign":
                    other = connections.MySQLRuntimeConnections(self.destination,
                        expected_revision=self.resources._revision,
                        expected_history=self.resources._history)
                    self.addCleanup(other.close)
                    unit._structural_profile_owner = other
                elif kind == "utility":
                    unit._structural_profile_owner = object()
                elif kind == "custom":
                    class CustomUnit(unit_of_work.MySQLUnitOfWork):
                        pass
                    unit = CustomUnit(connection)
                    unit._structural_profile_owner = self.resources
                elif kind == "exposed":
                    connection.native_for_validation()
                replacement = (patch.object(unit_of_work, "writer_profile_dependencies",
                    Mock(side_effect=AssertionError("Custom reader must not select a profile")))
                    if kind == "reader" else nullcontext())
                with replacement, self.writer(unit) as scope:
                    self.assertIsNotNone(self.acquire(unit, scope))
        self.assertEqual(self.query.call_count, 1)
        self.assertEqual(self.audit.call_count, 8)

    def test_utility_pool_without_selection_pins_keeps_full_audit(self):
        self.resources._revision = None
        self.warm()
        self.warm()
        self.query.assert_not_called()
        self.assertEqual(self.audit.call_count, 2)
        self.assertIsNone(self.resources._structural_profile)

    def test_revision_only_and_custom_history_owners_keep_full_audit(self):
        for history in (None, object()):
            with self.subTest(history=type(history).__name__):
                self.resources._history = history
                self.warm()
                self.warm()
        self.query.assert_not_called()
        self.assertEqual(self.audit.call_count, 4)
        self.assertIsNone(self.resources._structural_profile)

    def test_native_context_differs_from_original_before_dependency_read(self):
        with self.resources.session() as (_, unit), self.writer(unit) as scope:
            changed = replace(scope.native_observation, context=("other", "p", "NONE"))
            self.assertIsNone(unit._writer_mutation_profile(changed))
        self.query.assert_not_called()
        self.audit.assert_not_called()
