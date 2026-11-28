"""SQL Server ownership control-flow checks; native reset proof runs separately."""

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.transactions.connections import ConnectionOpenCleanupError
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerCleanupReceipt,
    SQLServerConnection,
    SQLServerDestination,
    allow_migration_statements,
    writer_row_timeout,
)
from branespace.data_layer.sqlserver.transactions import ownership
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _Cursor:
    description = None

    def __init__(self):
        self.closed = False
        self.executions = 0

    def execute(self, *_args):
        if self.closed:
            raise RuntimeError("Closed fixture cursor")
        self.executions += 1
        return self

    def fetchone(self):
        return None

    def nextset(self):
        return False

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _Native:
    autocommit = True

    def __init__(self):
        self.closed = False
        self.cursors = []

    def cursor(self):
        if self.closed:
            raise RuntimeError("Closed fixture connection")
        cursor = _Cursor()
        self.cursors.append(cursor)
        return cursor

    def close(self):
        self.closed = True


class SQLServerConnectionOwnershipTests(unittest.TestCase):
    def test_writer_row_timeout_preserves_observation_and_restores_the_driver(self):
        import pyodbc

        with (
            patch.object(pyodbc, "Connection", _Native),
            patch.object(_Native, "timeout", 5, create=True),
            self.owner.borrow(self.destination) as connection,
        ):
            transport = connection._lease.connection._transport
            self.assertFalse(connection._observation_disabled)
            with writer_row_timeout(connection, wait_for_locks=True):
                self.assertGreater(transport.timeout, 5)
            self.assertEqual(transport.timeout, 5)
            with writer_row_timeout(connection, wait_for_locks=False):
                self.assertEqual(transport.timeout, 5)
            transport.timeout = 0
            with writer_row_timeout(connection, wait_for_locks=True):
                self.assertEqual(transport.timeout, 0)
            self.assertFalse(connection._observation_disabled)
            self.assertFalse(connection._lease._transport.observation_exposed)

    def setUp(self):
        from branespace.data_layer.common.transactions.schema_current import (
            maintenance as schema_maintenance,
        )
        from branespace.data_layer.sqlserver.database import change_tracking, locks

        self.eligibility = change_tracking.change_tracking_eligible
        self.profile_audit = self.enterContext(
            patch.object(change_tracking, "change_tracking_eligible", return_value=True)
        )
        self.profile_head = self.enterContext(
            patch.object(schema_maintenance, "_head", return_value={"complete": 1, "revision": 1})
        )
        self.enterContext(
            patch.object(locks, "session_lock", side_effect=lambda *a, **k: nullcontext())
        )
        self.secret = "synthetic-first-credential"
        self.binding_reads = 0
        self.destination = SQLServerDestination(
            "127.0.0.1", 1433, "fixture", "dbo", "runtime", self.credential, local_tcp=True
        )
        self.native = []
        self.opened_bindings = []
        self.enterContext(patch.object(ownership, "open_connection", self.open_connection))
        self.enterContext(patch.object(ownership, "row", self.native_state))
        self.reset = self.enterContext(patch.object(ownership, "_configure_session"))
        self.owner = ownership.SQLServerRuntimeConnections(self.destination)

    def tearDown(self):
        if not self.owner.state().closing:
            self.owner.close()

    def credential(self):
        self.binding_reads += 1
        return self.secret

    def test_migration_duration_keeps_the_operator_handle_owned_and_rejects_runtime(self):
        native = _Native()
        native.timeout = 5
        operator = SQLServerConnection(native, self.destination)
        allow_migration_statements(operator)
        self.assertEqual(native.timeout, 0)
        self.assertFalse(operator._raw_exposed)
        native.timeout = 5
        operator._runtime_owned = True
        with self.assertRaises(ConversationStorageError):
            allow_migration_statements(operator)
        self.assertEqual(native.timeout, 5)

    @contextmanager
    def proof_provider(self, *, retain):
        from contextlib import suppress

        from branespace.data_layer.sqlserver.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        resources = ownership.SQLServerRuntimeConnections(self.destination, retain=retain)
        provider = composition.SQLServerConversationProofProvider(
            self.destination, identity.store_id, expected_history=history, connections=resources
        )
        try:
            with patch.object(
                composition, "require_current_session_admission", return_value=history
            ):
                yield provider
        finally:
            with suppress(CoreStorageUnavailable):
                resources.close()

    def test_provider_factories_withhold_failed_native_cleanup_and_preserve_body(self):
        from .fixture import assert_provider_cleanup_boundary

        @contextmanager
        def open_session(entry, readonly):
            with (
                self.proof_provider(retain=False) as provider,
                getattr(provider, entry)(readonly=readonly) as yielded,
            ):
                session = getattr(yielded, "_session", yielded)

                def fail_close():
                    self.native[-1].close = Mock(side_effect=OSError("native close failed"))

                yield session, fail_close

        assert_provider_cleanup_boundary(self, open_session)

    def test_direct_writer_refusal_requires_confirmed_provider_cleanup(self):
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
            TransactionOutcomeUnknownError,
        )

        self.enterContext(patch.object(unit_of_work, "in_transaction", return_value=False))
        self.enterContext(patch.object(unit_of_work, "execute"))
        self.enterContext(
            patch.object(
                SQLServerUnitOfWork, "_acquire_writer_gate", return_value={"singleton": -1}
            )
        )
        for entry in ("session", "phase_session"):
            for retain in (True, False):
                for fault, expected in (
                    ("clean", TransactionAdmissionBusy),
                    ("release", TransactionOutcomeUnknownError),
                    ("retire", TransactionOutcomeUnknownError),
                    ("forged", TransactionError),
                    ("stale", TransactionError),
                ):
                    with (
                        self.subTest(entry=entry, retain=retain, fault=fault),
                        self.proof_provider(retain=retain) as provider,
                        self.assertRaises(expected) as caught,
                        getattr(provider, entry)(wait_for_locks=False) as yielded,
                    ):
                        session = getattr(yielded, "_session", yielded)
                        manager = session.transactions
                        if fault == "retire":
                            manager.retire = Mock(return_value=False)
                        if fault == "release":
                            if retain:
                                provider.connections._reset = Mock(
                                    side_effect=OSError("reset failed")
                                )
                            else:
                                self.native[-1].close = Mock(side_effect=OSError("close failed"))
                        if fault == "forged":
                            raise TransactionAdmissionBusy("Unrelated borrower exception")
                        writer = (
                            session.admission_transaction()
                            if entry == "session"
                            else yielded.admitted_transaction(defer_unstarted=True)
                        )
                        try:
                            with writer:
                                self.fail("A refused writer entered")
                        except TransactionAdmissionBusy as refused:
                            original = refused
                            if fault == "stale":
                                with (
                                    patch.object(
                                        manager, "_owns_read_admission", return_value=False
                                    ),
                                    patch.object(
                                        unit_of_work,
                                        "in_transaction",
                                        side_effect=ValueError("next read"),
                                    ),
                                    self.assertRaises(ValueError),
                                    manager.coherent_read(),
                                ):
                                    self.fail("Next native read was unavailable")
                            raise
                    self.assertIs(type(caught.exception), expected)
                    if fault == "clean":
                        self.assertIs(caught.exception, original)
                        self.assertTrue(session._fact_cleanup_receipt.confirmed)
                    else:
                        self.assertFalse(session._fact_cleanup_receipt.confirmed)

    @contextmanager
    def open_connection(self, destination, *, strict_cleanup, cleanup_receipt=None):
        self.assertTrue(strict_cleanup)
        self.opened_bindings.append(destination.password())
        native = _Native()
        self.native.append(native)
        connection = SQLServerConnection(native, destination)
        connection._principal = destination.user
        connection._native_identity = (5, 2, b"runtime", len(self.native))
        try:
            yield connection
        finally:
            native.close()
            if cleanup_receipt is not None:
                cleanup_receipt.confirmed = True

    def native_state(self, connection, _sql):
        self.assertIs(type(connection), SQLServerConnection)
        return dict(
            depth=0,
            state=0,
            db="fixture",
            principal="runtime",
            login="runtime",
            namespace="dbo",
            implicit_transactions=0,
            database_id=5,
            user_id=2,
            login_sid=b"runtime",
            session_id=connection._native_identity[3],
        )

    def test_foreign_destination_is_rejected_before_binding_or_transport(self):
        for destination in (
            replace(self.destination, database="foreign"),
            replace(self.destination, user="foreign"),
            replace(self.destination, password=lambda: "synthetic-other-credential"),
        ):
            with (
                self.subTest(destination=destination.database),
                self.assertRaises(ConversationStorageError),
                self.owner.borrow(destination),
            ):
                self.fail("A foreign destination borrowed the selected owner.")
        self.assertEqual(self.binding_reads, 0)
        self.assertEqual(self.native, [])
        self.assertEqual(self.owner.state().owned, 0)

    def test_replaced_provider_cannot_retain_an_owner_for_another_destination(self):
        from branespace.data_layer.sqlserver.agents.composition.provider import (
            SQLServerConversationProofProvider,
        )

        provider = SQLServerConversationProofProvider(
            self.destination, str(uuid4()), connections=self.owner
        )
        foreign = replace(provider, destination=replace(self.destination, database="foreign"))
        with self.assertRaises(ConversationStorageError), foreign.session(readonly=True):
            self.fail("A replaced provider opened the previous destination.")
        reader = foreign.preparation_reader()
        with self.assertRaises(ConversationStorageError), reader._open():
            self.fail("A foreign confirmation reader opened the previous destination.")
        reader.close()
        self.assertEqual(self.binding_reads, 0)
        self.assertEqual(self.native, [])

    def test_bound_owner_rejects_replaced_or_missing_selection_pins_before_binding(self):
        revision, history = object(), object()
        owner = ownership.SQLServerRuntimeConnections(
            self.destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(owner.close)
        for requested in (
            {},
            {"expected_revision": object(), "expected_history": history},
            {"expected_revision": revision, "expected_history": object()},
        ):
            with (
                self.assertRaises(ConversationStorageError),
                owner.borrow(self.destination, **requested),
            ):
                self.fail("A different selection used the retained owner.")
        self.assertEqual(self.binding_reads, 0)
        self.assertEqual(self.native, [])
        with owner.borrow(
            self.destination, expected_revision=revision, expected_history=history, readonly=True
        ):
            pass
        self.assertEqual(len(self.native), 1)

    def test_explicit_unbound_owner_allows_fresh_logical_selection_pins(self):
        for _ in range(2):
            with self.owner.borrow(
                self.destination,
                expected_revision=object(),
                expected_history=object(),
                readonly=True,
            ):
                pass
        self.assertEqual(len(self.native), 1)

    def selected_owner(self):
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        revision = CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest)
        history = CoreHistoryAdmission(identity, identity.history_id)
        owner = ownership.SQLServerRuntimeConnections(
            self.destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(owner.close)
        return owner, dict(expected_revision=revision, expected_history=history)

    def test_selected_physical_profile_audits_once_and_new_transports_reaudit(self):
        owner, pins = self.selected_owner()
        for _ in range(3):
            with owner.borrow(self.destination, **pins) as connection:
                self.assertIs(owner.clock_profile(connection), True)
                self.assertIs(owner.clock_profile(connection), True)
        self.profile_audit.assert_called_once()
        self.profile_head.assert_called_once()
        with owner.borrow(self.destination, readonly=True, **pins) as connection:
            self.assertIs(owner.clock_profile(connection), True)
        self.assertEqual(self.profile_audit.call_count, 2)
        self.assertEqual(len(self.native), 2)

    def test_alternate_clock_callers_use_only_exact_selected_physical_profile(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            self.assertIs(self.eligibility(connection), True)
            owner.changes.invalidate_structure()
            with self.assertRaises(TransactionScopeError):
                self.eligibility(connection)
        self.profile_audit.assert_called_once()

    def test_fixed_currentness_reads_context_without_repeating_full_schema_head(self):
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.data_layer.sqlserver.transactions import fixed_reads

        owner, pins = self.selected_owner()
        context = dict(
            profile_database_id=5,
            profile_user_id=2,
            profile_login_sid=b"runtime",
            profile_namespace="dbo",
            profile_phase="ready",
        )
        with owner.borrow(self.destination, readonly=True, **pins) as connection:
            unit = SQLServerUnitOfWork(connection, readonly=True)
            session = SimpleNamespace(_connection=connection, transactions=unit)
            with (
                patch.object(fixed_reads, "read_boundary", side_effect=lambda _: nullcontext()),
                patch.object(fixed_reads, "rows", return_value=(context,)) as reads,
                patch.object(
                    fact_readers, "_current_clock", return_value=("admitted", "clock")
                ) as clock,
            ):
                components = object()
                with fixed_reads.currentness_snapshot(session, components) as result:
                    self.assertEqual(result[:2], ("admitted", "clock"))
                clock.assert_called_once_with(session, components, eligible=True)
                reads.assert_called_once()
                self.assertNotIn("core_schema_current", reads.call_args.args[1])
        self.profile_audit.assert_called_once()

    def test_fresh_native_context_must_match_physical_audit_before_clock_reuse(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            unit = SQLServerUnitOfWork(connection)
            self.assertTrue(unit._physical_clock_profile((5, 2, b"runtime", "dbo")))
            for context in (
                (6, 2, b"runtime", "dbo"),
                (5, 3, b"runtime", "dbo"),
                (5, 2, b"other", "dbo"),
                (5, 2, b"runtime", "other"),
            ):
                with self.subTest(context=context), self.assertRaises(TransactionScopeError):
                    unit._physical_clock_profile(context)

    def test_selected_profile_is_evicted_and_reaudited_after_own_maintenance(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins):
            pass
        first = self.native[-1]
        owner.changes.invalidate_structure()
        with owner.borrow(self.destination, **pins) as connection:
            self.assertTrue(first.closed)
            self.assertIs(owner.clock_profile(connection), True)
        self.assertEqual(self.profile_audit.call_count, 2)
        self.assertEqual(len(self.native), 2)

    def test_selected_active_profile_rejects_generation_change_and_retires_on_return(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            self.assertIs(owner.clock_profile(connection), True)
            owner.changes.invalidate_structure()
            with self.assertRaises(TransactionScopeError):
                owner.clock_profile(connection)
        self.assertTrue(self.native[-1].closed)
        self.assertEqual(owner._clock_profiles, {})

    def test_selected_profile_failure_closes_before_any_borrower_is_exposed(self):
        owner, pins = self.selected_owner()
        for audit, complete in ((False, 1), (True, 0)):
            self.profile_audit.return_value = audit
            self.profile_head.return_value = {"complete": complete, "revision": 1}
            with (
                self.subTest(audit=audit),
                self.assertRaises(ConversationStorageError),
                owner.borrow(self.destination, **pins),
            ):
                self.fail("An unaudited SQL Server transport was exposed")
            self.assertTrue(self.native[-1].closed)
            self.assertEqual(owner._clock_profiles, {})
            self.assertEqual(owner.state().owned, 0)

    def test_selected_profile_rejects_foreign_owner_raw_handle_and_changed_identity(self):
        owner, pins = self.selected_owner()
        other, _ = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            native = connection.native_for_validation()
            for lookup, candidate in ((other, connection), (owner, native)):
                with self.assertRaises(TransactionScopeError):
                    lookup.clock_profile(candidate)
            identity = native._native_identity
            native._native_identity = (*identity[:3], identity[3] + 1)
            with self.assertRaises(TransactionScopeError):
                owner.clock_profile(connection)
            native._native_identity = identity

    def test_selected_profile_rejects_changed_history_pin(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            history = owner._history
            owner._history = replace(history, anchor_id=str(uuid4()), anchor_digest="f" * 64)
            with self.assertRaises(TransactionScopeError):
                owner.clock_profile(connection)
            owner._history = history

    def test_foreign_core_maintenance_revision_discards_then_reaudits_physical_profile(self):
        owner, pins = self.selected_owner()
        with owner.borrow(self.destination, **pins) as connection:
            unit = SQLServerUnitOfWork(connection)
            unit._require_structure_revision(1)
            with self.assertRaises(TransactionScopeError):
                unit._require_structure_revision(2)
            self.assertTrue(connection.discarded)
        self.assertTrue(self.native[-1].closed)
        self.profile_head.return_value = {"complete": 1, "revision": 2}
        with owner.borrow(self.destination, **pins) as connection:
            SQLServerUnitOfWork(connection)._require_structure_revision(2)
        self.assertEqual(self.profile_audit.call_count, 2)

    def test_warm_borrows_reuse_physical_transport_with_new_logical_owners(self):
        with self.owner.borrow(self.destination, readonly=True) as first:
            unit = SQLServerUnitOfWork(first, readonly=True)
            native = first.native_for_validation()
        with self.owner.borrow(self.destination, readonly=True) as second:
            self.assertIs(second.native_for_validation(), native)
            self.assertIsNot(second, first)
            with self.assertRaises(TransactionScopeError):
                unit._require_idle()
        self.assertEqual(len(self.native), 1)
        self.assertEqual(self.binding_reads, 2)
        self.assertEqual(self.owner.state().idle, 1)
        self.assertEqual(self.reset.call_count, 2)

    def test_fixed_read_cleanup_returns_without_reobserving_or_resetting(self):
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _snapshot

        with patch.object(ownership, "row", side_effect=AssertionError("redundant idle query")):
            for _ in range(2):
                receipt = SQLServerCleanupReceipt()
                with self.owner.borrow(
                    self.destination, readonly=True, cleanup_receipt=receipt
                ) as connection:
                    with _snapshot(SQLServerUnitOfWork(connection, readonly=True)):
                        pass
                    self.assertFalse(receipt.confirmed)
                self.assertTrue(receipt.confirmed)
        self.assertEqual(len(self.native), 1)
        self.assertEqual(self.owner.state().idle, 1)
        self.reset.assert_not_called()

    def test_fixed_read_cleanup_cannot_cover_activity_before_or_after_its_program(self):
        from branespace.data_layer.sqlserver.database.connection import owned_cursor
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _snapshot

        for before in (True, False):
            with (
                self.subTest(before=before),
                self.owner.borrow(self.destination, readonly=True) as connection,
            ):

                def activity():
                    with owned_cursor(connection) as cursor:
                        cursor.execute("SET ROWCOUNT 1")

                if before:
                    activity()
                with _snapshot(SQLServerUnitOfWork(connection, readonly=True)):
                    pass
                if not before:
                    activity()
        self.assertEqual(self.reset.call_count, 2)

    def test_fixed_read_cleanup_does_not_survive_the_original_borrow(self):
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _snapshot

        with (
            self.owner.borrow(self.destination, readonly=True) as connection,
            _snapshot(SQLServerUnitOfWork(connection, readonly=True)),
        ):
            pass
        self.reset.assert_not_called()
        with self.owner.borrow(self.destination, readonly=True):
            pass
        self.assertEqual(len(self.native), 1)
        self.reset.assert_called_once()

    def test_raw_exposure_after_fixed_read_discards_the_transport(self):
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _snapshot

        with self.owner.borrow(self.destination, readonly=True) as connection:
            with _snapshot(SQLServerUnitOfWork(connection, readonly=True)):
                pass
            self.assertIs(connection.native_for_validation()._native, self.native[0])
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.owner.state().idle, 0)
        self.reset.assert_not_called()

    def test_failed_fixed_cleanup_never_releases_or_reuses_the_transport(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        control = fixed_reads._control

        def failed(connection, statement):
            control(connection, statement)
            if statement == fixed_reads._END:
                raise OSError("lost native cleanup reply")

        receipt = SQLServerCleanupReceipt()
        with (
            self.owner.borrow(
                self.destination, readonly=True, cleanup_receipt=receipt
            ) as connection,
            patch.object(fixed_reads, "_control", failed),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            fixed_reads._snapshot(SQLServerUnitOfWork(connection, readonly=True)),
        ):
            pass
        self.assertFalse(receipt.confirmed)
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.owner.state().idle, 0)
        self.reset.assert_not_called()

    def test_captured_methods_and_unclosed_cursor_cannot_escape_their_borrow(self):
        with self.owner.borrow(self.destination, readonly=True) as first:
            cursor = first.cursor()
            execute, new_cursor = cursor.execute, first.cursor
        self.assertTrue(self.native[0].cursors[0].closed)
        with self.owner.borrow(self.destination, readonly=True) as second:
            for action in (lambda: execute("SELECT 1"), new_cursor, lambda: first.autocommit):
                with self.assertRaises(TransactionScopeError):
                    action()
            with second.cursor() as current:
                current.execute("SELECT 1")
        self.assertEqual(len(self.native), 2)

    def test_captured_connection_method_is_fenced_when_same_transport_is_reassigned(self):
        with self.owner.borrow(self.destination, readonly=True) as first:
            new_cursor = first.cursor
        with (
            self.owner.borrow(self.destination, readonly=True),
            self.assertRaises(TransactionScopeError),
        ):
            new_cursor()
        self.assertEqual(len(self.native), 1)

    def test_raw_native_exposure_discards_transport(self):
        with self.owner.borrow(self.destination, readonly=True) as connection:
            self.assertIs(connection.native_for_validation()._native, self.native[0])
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.owner.state().owned, 0)
        self.reset.assert_not_called()

    def test_changed_binding_discards_old_idle_handle_before_opening(self):
        with self.owner.borrow(self.destination, readonly=True):
            pass
        self.secret = "synthetic-second-credential"
        with self.owner.borrow(self.destination, readonly=True):
            pass
        self.assertEqual(self.opened_bindings, ["synthetic-first-credential", self.secret])
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.binding_reads, 2)

    def test_unavailable_fresh_credential_cannot_reuse_authenticated_idle_handle(self):
        with self.owner.borrow(self.destination, readonly=True):
            pass
        self.secret = None
        with (
            self.assertRaises(ConversationStorageError),
            self.owner.borrow(self.destination, readonly=True),
        ):
            self.fail("Unavailable credential admitted reuse")
        self.assertEqual(len(self.native), 1)
        self.assertEqual(self.owner.state().active, 0)

    def test_body_failure_discards_without_reset_and_preserves_original(self):
        original = ValueError("synthetic body failure")
        with (
            self.assertRaises(ValueError) as raised,
            self.owner.borrow(self.destination) as connection,
        ):
            unit = SQLServerUnitOfWork(connection)
            raise original
        self.assertIs(raised.exception, original)
        self.assertTrue(self.native[0].closed)
        self.assertFalse(unit.retire())
        self.reset.assert_not_called()

    def test_native_failure_keeps_the_existing_content_free_storage_error_boundary(self):
        with (
            self.assertRaises(ConversationStorageError) as raised,
            self.owner.borrow(self.destination),
        ):
            raise ownership.NativeError("synthetic private native details")
        self.assertNotIn("private", str(raised.exception))
        self.assertTrue(self.native[0].closed)
        self.reset.assert_not_called()

    def test_swallowed_unknown_transaction_cannot_mark_transport_reusable(self):
        with self.owner.borrow(self.destination) as connection:
            unit = SQLServerUnitOfWork(connection)
            unit._uncertain = True
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.owner.state().owned, 0)
        self.reset.assert_not_called()

    def test_reset_failure_preserves_completed_result_but_fences_admission_and_close(self):
        self.reset.side_effect = OSError("synthetic reset failure")
        completed = False
        with self.owner.borrow(self.destination):
            completed = True
        self.assertTrue(completed)
        self.assertTrue(self.native[0].closed)
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        with self.assertRaises(CoreStorageUnavailable), self.owner.borrow(self.destination):
            self.fail("Reset failure admitted another borrower")
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_changed_native_namespace_is_not_reset_or_reused(self):
        with (
            patch.object(ownership, "row", return_value={"db": "foreign"}),
            self.owner.borrow(self.destination, readonly=True),
        ):
            pass
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        self.assertTrue(self.native[0].closed)
        self.reset.assert_not_called()
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_operator_owner_is_distinct_and_does_not_retain_connections(self):
        operator = ownership.SQLServerRuntimeConnections(self.destination, retain=False)
        for _ in range(2):
            with operator.borrow(self.destination, readonly=True):
                pass
        self.assertEqual(len(self.native), 2)
        self.assertEqual(operator.state().owned, 0)
        operator.close()

    def test_nonretaining_cleanup_waits_for_exact_native_close_without_reset(self):
        self.owner.close()
        self.owner = ownership.SQLServerRuntimeConnections(self.destination, retain=False)
        receipt = SQLServerCleanupReceipt()
        with (
            patch.object(ownership, "row", wraps=self.native_state) as observed,
            self.owner.borrow(
                self.destination, readonly=True, cleanup_receipt=receipt
            ) as connection,
        ):
            SQLServerUnitOfWork(connection)
            self.assertFalse(receipt.confirmed)
        self.assertTrue(receipt.confirmed)
        self.assertTrue(self.native[-1].closed)
        self.assertEqual(self.owner.state().owned, 0)
        self.assertIsNone(self.owner._structural_profile)
        self.assertEqual(observed.call_count, 1)
        self.reset.assert_not_called()

    def test_nonretaining_close_failure_withholds_receipt_and_fences_owner(self):
        self.owner.close()
        self.owner = ownership.SQLServerRuntimeConnections(self.destination, retain=False)
        receipt = SQLServerCleanupReceipt()
        with self.owner.borrow(
            self.destination, readonly=True, cleanup_receipt=receipt
        ) as connection:
            SQLServerUnitOfWork(connection)
            self.native[-1].close = Mock(side_effect=OSError("synthetic close failure"))
        self.assertFalse(receipt.confirmed)
        self.assertEqual(self.owner.state().failed_closures, 1)
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_nonretaining_unknown_transaction_is_not_certified_by_native_close(self):
        self.owner.close()
        self.owner = ownership.SQLServerRuntimeConnections(self.destination, retain=False)
        receipt = SQLServerCleanupReceipt()
        with self.owner.borrow(
            self.destination, readonly=True, cleanup_receipt=receipt
        ) as connection:
            SQLServerUnitOfWork(connection)._uncertain = True
        self.assertFalse(receipt.confirmed)
        self.assertTrue(self.native[-1].closed)
        self.reset.assert_not_called()

    def test_nonretaining_active_native_transaction_withholds_receipt(self):
        self.owner.close()
        self.owner = ownership.SQLServerRuntimeConnections(self.destination, retain=False)
        receipt = SQLServerCleanupReceipt()
        with (
            patch.object(ownership, "row", return_value={"depth": 1}),
            self.owner.borrow(
                self.destination, readonly=True, cleanup_receipt=receipt
            ) as connection,
        ):
            SQLServerUnitOfWork(connection)
        self.assertFalse(receipt.confirmed)
        self.assertEqual(self.owner.state().cleanup_failures, 1)
        self.assertTrue(self.native[-1].closed)
        self.reset.assert_not_called()
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()


class SQLServerSelectedOwnerCompositionTests(unittest.TestCase):
    def test_personal_facets_and_confirmation_readers_share_one_lazy_owner(self):
        from branespace.data_layer.sqlserver.database.destination import SQLServerCoreDestination
        from branespace.data_layer.sqlserver.runtime.provider import compose_core_storage

        destination = SQLServerDestination(
            "127.0.0.1", 1433, "fixture", "dbo", "runtime", lambda: "synthetic", local_tcp=True
        )
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        revision = CoreStorageRevision(identity, 1, "1" * 64, identity.bootstrap_digest)
        target = SimpleNamespace(
            host=destination.host,
            port=destination.port,
            database=destination.database,
            namespace=destination.namespace,
            runtime=lambda _vault: destination,
            operator=lambda _vault: replace(destination, user="operator"),
        )
        context = SimpleNamespace(
            destination=b"fixture", credentials=object(), revision=revision, history=None
        )
        with patch.object(SQLServerCoreDestination, "from_bytes", return_value=target):
            services = compose_core_storage(context)
        owner = services.conversations.connections
        self.assertEqual(owner._revision, revision)
        self.assertIsNone(owner._history)
        self.assertIs(services.configuration.connections, owner)
        self.assertIs(services.statistics._connections, owner)
        self.assertIs(services.browser_bindings._connections, owner)
        self.assertIs(services.conversations.preparation_reader()._connections, owner)
        self.assertIs(services.configuration.preparation_reader()._connections, owner)
        self.assertEqual(owner.state().owned, 0)
        services.close()
        self.assertTrue(owner.state().closed)


class SQLServerFailedOpenCleanupTests(unittest.TestCase):
    def test_standalone_recovery_cleanup_uses_only_its_operation_exception(self):
        from branespace.data_layer.sqlserver.database import connection

        from .fixture import assert_standalone_recovery_cleanup

        destination = SQLServerDestination(
            "127.0.0.1", 1433, "fixture", "dbo", "runtime", lambda: "synthetic", local_tcp=True
        )

        @contextmanager
        def open_session(close_error):
            native = Mock()
            native.getinfo.return_value = "18.6"
            native.close.side_effect = close_error
            receipt = SQLServerCleanupReceipt()
            with (
                patch.object(connection.pyodbc, "connect", return_value=native),
                patch.object(connection, "_configure_session"),
                patch.object(
                    connection,
                    "row",
                    return_value=dict(
                        version=17,
                        db=destination.database,
                        principal=destination.user,
                        namespace=destination.namespace,
                        login=destination.user,
                        owns_database=0,
                        snapshots=1,
                        database_id=5,
                        user_id=2,
                        login_sid=b"runtime",
                        session_id=7,
                    ),
                ),
                connection.open_connection(
                    destination, namespace_required=False, cleanup_receipt=receipt
                ),
            ):
                yield receipt, native.close

        assert_standalone_recovery_cleanup(self, open_session, connection.__name__)

    def test_failed_initialization_and_unconfirmed_close_remain_owned_and_fenced(self):
        from branespace.data_layer.sqlserver.database import connection

        destination = SQLServerDestination(
            "127.0.0.1", 1433, "fixture", "dbo", "runtime", lambda: "synthetic", local_tcp=True
        )
        native = Mock()
        native.getinfo.return_value = "18.6"
        native.close.side_effect = OSError("synthetic lost close reply")
        owner = ownership.SQLServerRuntimeConnections(destination)
        with (
            patch.object(connection.pyodbc, "connect", return_value=native),
            patch.object(
                connection, "_configure_session", side_effect=RuntimeError("setup failed")
            ),
            self.assertRaises(ConnectionOpenCleanupError),
            owner.borrow(destination, readonly=True),
        ):
            self.fail("Unconfirmed setup cleanup exposed a connection")
        self.assertEqual(owner.state().owned, 1)
        self.assertEqual(owner.state().failed_closures, 1)
        with self.assertRaises(CoreStorageUnavailable):
            owner.close()
        native.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
