"""PostgreSQL ownership control flow against a synthetic native driver.

These tests do not certify PostgreSQL SQL execution or native session reset.
"""

import hashlib
import importlib.util
import tempfile
import unittest
from contextlib import nullcontext, suppress
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class _Cursor:
    def __init__(self, connection, statement):
        self.connection, self.statement = connection, statement
        self.closed = False
        self.close_error = None
        self.statusmessage = "ROLLBACK" if statement == "ROLLBACK" else "OK"

    def fetchone(self):
        return {"oid": 1} if self.statement.startswith("SELECT oid") else None

    def close(self):
        if self.close_error is not None:
            raise self.close_error
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class _Native:
    def __init__(self, status):
        self.status = status
        self.info = SimpleNamespace(transaction_status=status.IDLE)
        self.autocommit, self.closed = True, False
        self.row_factory = None
        self.statements, self.cursors = [], []
        self.reset_error = self.close_error = self.configure_error = self.rollback_error = None
        self.close_calls = 0

    def execute(self, statement, parameters=None):
        if not isinstance(statement, str):
            statement = statement.as_string()
        self.statements.append(statement)
        if statement.startswith("SELECT oid") and self.configure_error is not None:
            raise self.configure_error
        if statement == "DISCARD ALL" and self.reset_error is not None:
            raise self.reset_error
        if statement.startswith("BEGIN"):
            self.info.transaction_status = self.status.INTRANS
        elif statement in ("ROLLBACK", "COMMIT"):
            self.info.transaction_status = self.status.IDLE
            if statement == "ROLLBACK" and self.rollback_error is not None:
                raise self.rollback_error
        cursor = _Cursor(self, statement)
        self.cursors.append(cursor)
        return cursor

    def close(self):
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error
        self.closed = True

    def add_notice_handler(self, callback):
        pass


@unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires the optional PostgreSQL driver")
class PostgreSQLConnectionOwnerTests(unittest.TestCase):
    def setUp(self):
        from psycopg.pq import TransactionStatus

        from branespace.data_layer.postgresql.database import connection, schema
        from branespace.data_layer.postgresql.transactions import change_tracking

        self.module, self.status = connection, TransactionStatus
        self.natives, self.options = [], []
        self.password, self.resolutions = "synthetic-password-a", 0
        self.configure = lambda native: None
        self.enterContext(patch.object(connection.psycopg, "connect", side_effect=self.connect))
        self.profile_audit = self.enterContext(
            patch.object(change_tracking, "require_physical_mutation_profile", return_value=1)
        )
        self.enterContext(
            patch.object(schema, "_initialization_lock", side_effect=lambda *a, **k: nullcontext())
        )
        self.enterContext(
            patch.object(schema, "_custody_lock", side_effect=lambda *a, **k: nullcontext())
        )

    def resolve(self):
        self.resolutions += 1
        return self.password

    def test_provider_factories_withhold_failed_native_cleanup_and_preserve_body(self):
        from contextlib import contextmanager
        from uuid import uuid4

        from branespace.data_layer.postgresql.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )

        from .fixture import assert_provider_cleanup_boundary

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)

        @contextmanager
        def open_session(entry, readonly):
            resources = self.owner()
            provider = composition.PostgreSQLConversationProofProvider(
                resources.destination,
                identity.store_id,
                expected_history=history,
                connection_owner=resources,
            )
            try:
                with (
                    patch.object(
                        composition, "require_current_session_admission", return_value=history
                    ),
                    getattr(provider, entry)(readonly=readonly) as yielded,
                ):
                    session = getattr(yielded, "_session", yielded)

                    def fail_close():
                        self.natives[-1].close_error = OSError("native close failed")
                        session._connection.add_notice_handler(lambda _: None)

                    yield session, fail_close
            finally:
                self.drain(resources)

        # PostgreSQL already denies readonly failure at its lower native boundary.
        assert_provider_cleanup_boundary(self, open_session, read_error=ConversationStorageError)

    def connect(self, **options):
        native = _Native(self.status)
        self.configure(native)
        self.natives.append(native)
        self.options.append(options)
        return native

    def test_session_reports_only_current_writer_refusal_after_confirmed_release(self):
        from uuid import uuid4

        from psycopg.errors import LockNotAvailable

        from branespace.data_layer.postgresql.agents.composition import provider as composition
        from branespace.data_layer.postgresql.agents.composition import session as session_module
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
            TransactionOutcomeUnknownError,
        )

        def configure(native):
            execute = native.execute
            native.row_locked = True

            def query(statement, parameters=None, *, prepare=None):
                if str(statement).startswith("SELECT singleton") and native.row_locked:
                    native.info.transaction_status = self.status.INERROR
                    raise LockNotAvailable("synthetic native writer contention")
                reply = execute(statement, parameters)
                sql = reply.statement
                if sql.startswith("BEGIN ISOLATION LEVEL READ COMMITTED"):
                    reply.nextset = lambda: True
                    reply.fetchone = lambda: {"writer_statement_budget": None}
                elif sql.startswith("SELECT pg_try_advisory"):
                    reply.fetchone = lambda: {"admitted": True}
                elif sql.startswith("SELECT singleton"):
                    reply.fetchone = lambda: {"singleton": 1, "transaction_id": "7"}
                elif sql.startswith("SHOW transaction_read_only"):
                    reply.fetchone = lambda: {"transaction_read_only": "on"}
                elif "pg_current_xact_id()" in sql:
                    reply.fetchone = lambda: {
                        "transaction_id": "7",
                        "writes": 0,
                        "tracking": True,
                        "isolation": "repeatable read",
                        "readonly": "on",
                        "dml_only": True,
                        "snapshot": "fixture",
                    }
                elif sql == "COMMIT":
                    reply.statusmessage = "COMMIT"
                return reply

            native.execute = query

        self.configure = configure
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        for module in (composition, session_module):
            self.enterContext(
                patch.object(module, "require_current_session_admission", return_value=history)
            )
        for pooled, phase, outcome in product(
            (False, True),
            (False, True),
            ("clean", "retirement", "close", "later_read", "later_write", "prior_write"),
        ):
            with self.subTest(pooled=pooled, phase=phase, outcome=outcome):
                resources = self.owner()
                provider = composition.PostgreSQLConversationProofProvider(
                    resources.destination,
                    identity.store_id,
                    expected_history=history,
                    connection_owner=resources if pooled else None,
                )
                entry = provider.phase_session if phase else provider.session
                refused = None
                with self.assertRaises(TransactionError) as raised, entry() as owner:
                    session = owner._session if phase else owner
                    boundary = owner.admitted_transaction if phase else owner.transaction
                    native = self.natives[-1]
                    if outcome == "prior_write":
                        native.row_locked = False
                        with session.transaction():
                            pass
                        native.row_locked = True
                    try:
                        with boundary():
                            self.fail("The refused writer entered its body")
                    except TransactionAdmissionBusy as error:
                        refused = error
                        if phase and outcome != "prior_write":
                            self.assertTrue(owner.writer_admission_refused(error))
                            self.assertFalse(
                                owner.writer_admission_refused(TransactionAdmissionBusy())
                            )
                        if outcome == "retirement":
                            session.transactions._retire_observation()
                        elif outcome == "close":
                            native.close_error = OSError("native close failure")
                            if pooled:
                                session._connection.add_notice_handler(lambda _: None)
                        elif outcome in ("later_read", "later_write"):
                            native.row_locked = False
                            with (
                                session.read_snapshot()
                                if outcome == "later_read"
                                else session.transaction()
                            ):
                                pass
                        raise
                self.assertIsNotNone(refused)
                if outcome == "clean":
                    self.assertIs(raised.exception, refused)
                elif outcome in ("retirement", "close"):
                    self.assertIsInstance(raised.exception, TransactionOutcomeUnknownError)
                else:
                    self.assertIs(type(raised.exception), TransactionError)
                self.assertEqual(session._fact_cleanup_receipt.confirmed, outcome == "clean")
                if phase:
                    self.assertEqual(owner.closed_cleanup_confirmed, outcome == "clean")

    def test_private_closed_read_profile_reuses_without_generic_reset_and_revokes_old_handles(self):
        def context(native):
            native.info.dbname, native.info.user = "synthetic", "runtime"
            native.info.parameter_status = lambda name: "on"
            native.prepare_threshold = None

        self.configure = context
        owner = self.owner()
        receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: True)
        with owner._closed_read_connection(cleanup_receipt=receipt) as first:
            native = first.native_for_validation()
            captured = first.execute
            cursor = first.execute("SELECT 1")
        self.assertTrue(cursor._native.closed)
        self.assertTrue(receipt.confirmed)
        native.statements.clear()
        with owner._closed_read_connection(cleanup_receipt=receipt) as second:
            self.assertIs(second.native_for_validation(), native)
            with self.assertRaises(TransactionScopeError):
                captured("SELECT 1")
            second.execute("SELECT 1").close()
        self.assertEqual(native.statements, ["SELECT 1"])
        with owner.connection(readonly=True):
            self.assertIsNot(self.natives[-1], native)

    def test_private_closed_read_context_or_cursor_cleanup_failure_fences_reuse(self):
        for defect in ("context", "cursor"):
            with self.subTest(defect=defect):

                def context(native):
                    native.info.dbname, native.info.user = "synthetic", "runtime"
                    native.info.parameter_status = lambda name: "on"
                    native.prepare_threshold = None

                self.configure = context
                owner = self.owner()
                receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: True)
                with (
                    self.assertRaises(ConversationStorageError),
                    owner._closed_read_connection(cleanup_receipt=receipt) as connection,
                ):
                    native = connection.native_for_validation()
                    if defect == "context":
                        native.info.parameter_status = lambda name: "off"
                    else:
                        cursor = connection.execute("SELECT 1")
                        cursor._native.close_error = OSError("fixture close failure")
                self.assertFalse(receipt.confirmed)
                self.assertGreater(owner.state().cleanup_failures, 0)

    def owner(self, **coordinates):
        arguments = dict(
            host="127.0.0.1",
            port=5432,
            database="synthetic",
            namespace="brane_test",
            user="runtime",
            password=self.resolve,
            local_tcp=True,
        )
        arguments.update(coordinates)
        owner = self.module.PostgreSQLConnectionOwner(
            self.module.PostgreSQLDestination(**arguments)
        )
        self.addCleanup(self.drain, owner)
        return owner

    def drain(self, owner):
        with suppress(CoreStorageUnavailable):
            owner.close()

    def borrow(self, owner, **options):
        return self.module.runtime_connection(owner.destination, connection_owner=owner, **options)

    def selected_owner(self):
        from uuid import uuid4

        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageRevision,
            CoreStoreIdentity,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        revision = CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest)
        history = CoreHistoryAdmission(identity, identity.history_id)
        owner = self.module.PostgreSQLConnectionOwner(
            self.owner().destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(self.drain, owner)
        return owner

    def test_selected_physical_profile_audits_once_per_transport(self):
        owner = self.selected_owner()
        for _ in range(3):
            with owner.connection(readonly=True):
                pass
        self.profile_audit.assert_called_once_with(self.natives[0], owner.destination)
        with owner.connection(readonly=False):
            pass
        self.assertEqual(len(self.natives), 2)
        self.assertEqual(self.profile_audit.call_count, 2)

    def test_own_maintenance_reopens_and_reaudits_selected_transport(self):
        owner = self.selected_owner()
        with owner.connection(readonly=True):
            pass
        first = self.natives[0]
        owner.changes.invalidate_structure()
        with owner.connection(readonly=True):
            self.assertTrue(first.closed)
        self.assertEqual(len(self.natives), 2)
        self.assertEqual(self.profile_audit.call_count, 2)

    def test_selected_profile_audit_failure_closes_before_exposing_transport(self):
        owner = self.selected_owner()
        self.profile_audit.side_effect = TransactionScopeError("Invalid clock fixture")
        with self.assertRaises(TransactionScopeError), owner.connection():
            self.fail("An unaudited PostgreSQL transport was exposed")
        self.assertTrue(self.natives[-1].closed)
        self.assertEqual(owner.state().owned, 0)

    def test_foreign_core_maintenance_revision_discards_then_reaudits_physical_profile(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        owner = self.selected_owner()
        with owner.connection() as connection:
            unit = PostgreSQLUnitOfWork(connection)
            unit._require_structure_revision(1)
            with self.assertRaises(TransactionScopeError):
                unit._require_structure_revision(2)
            self.assertTrue(connection.discarded)
        self.assertTrue(self.natives[-1].closed)
        self.profile_audit.return_value = 2
        with owner.connection() as connection:
            PostgreSQLUnitOfWork(connection)._require_structure_revision(2)
        self.assertEqual(self.profile_audit.call_count, 2)

    def test_lazy_owner_reuses_clean_native_but_resolves_credential_each_acquisition(self):
        owner = self.owner()
        self.assertEqual((len(self.natives), self.resolutions), (0, 0))
        for _ in range(3):
            with self.borrow(owner, readonly=True) as connection:
                connection.execute("SELECT synthetic").close()
                self.assertEqual(owner.state().active, 1)
            self.assertEqual(owner.state().active, 0)
        self.assertEqual((len(self.natives), self.resolutions), (1, 3))
        self.assertIsNone(self.options[0]["prepare_threshold"])
        native = self.natives[0]
        self.assertEqual(native.statements.count("DISCARD ALL"), 3)
        reset_batches = [s for s in native.statements if "; SET default_transaction" in s]
        self.assertEqual(len(reset_batches), 3)
        self.assertIn("read_only = on", reset_batches[0])
        self.assertTrue(all(cursor.closed for cursor in native.cursors))
        owner.close()
        self.assertTrue(native.closed)
        self.assertEqual(owner.state().owned, 0)

    def test_credential_rotation_retires_old_physical_binding(self):
        owner = self.owner()
        with self.borrow(owner):
            pass
        self.password = "synthetic-password-b"
        with self.borrow(owner):
            pass
        self.assertEqual(len(self.natives), 2)
        self.assertTrue(self.natives[0].closed)
        self.assertEqual(self.options[1]["password"], self.password)

    def test_revoked_credential_is_checked_before_reusing_idle_handle(self):
        owner = self.owner()
        with self.borrow(owner):
            pass
        prior = list(self.natives[0].statements)
        self.password = ""
        with self.assertRaises(ConversationStorageError), self.borrow(owner):
            self.fail("Revoked credential reused a connection")
        self.assertEqual(self.natives[0].statements, prior)
        self.assertEqual((owner.state().active, len(self.natives)), (0, 1))

    def test_pinned_trust_uses_private_snapshot_and_revalidates_before_warm_reuse(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        trust = directory / "trust.pem"
        content = b"synthetic native-driver trust input\n"
        trust.write_bytes(content)
        owner = self.owner(
            local_tcp=False,
            tls_root_certificate=trust,
            tls_root_sha256=hashlib.sha256(content).hexdigest(),
        )
        with self.borrow(owner):
            snapshot = Path(self.options[0]["sslrootcert"])
            self.assertNotEqual(snapshot, trust)
            self.assertEqual(snapshot.read_bytes(), content)
            trust.write_bytes(b"changed trust input")
            self.assertEqual(snapshot.read_bytes(), content)
        with self.assertRaises(ConversationStorageError), self.borrow(owner):
            self.fail("Changed pinned trust reused a connection")
        self.assertEqual(len(self.natives), 1)
        owner.close()
        self.assertFalse(snapshot.exists())

    def test_old_views_methods_and_cursors_cannot_reach_reused_native(self):
        from branespace.data_layer.postgresql.extensions.domain_records import (
            PostgreSQLDomainRecordProjectionStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        owner, receipt = self.owner(), self.module.PostgreSQLCleanupReceipt()
        with self.borrow(owner, cleanup_receipt=receipt) as connection:
            transactions = PostgreSQLUnitOfWork(connection)
            receipt.retirement = transactions.retire
            repository = PostgreSQLDomainRecordProjectionStore(
                connection,
                transactions=transactions,
                ownership=SimpleNamespace(require_private_scope=lambda _: None),
            )
            derived = repository.for_private_scope(
                SimpleNamespace(principal_id="p", private_space_id="s")
            )
            execute, cursor = connection.execute, connection.execute("SELECT synthetic")
        with self.borrow(owner) as new_connection:
            self.assertEqual(len(self.natives), 1)
            previous = tuple(self.natives[0].statements)
            for action in (
                lambda: execute("SELECT stale"),
                lambda: cursor.fetchone(),
                lambda: derived.get(
                    declaring_plugin_id="plugin", record_type_id="record", record_id="id"
                ),
                lambda: transactions.transaction().__enter__(),
            ):
                with self.subTest(action=action), self.assertRaises(TransactionScopeError):
                    action()
            self.assertEqual(tuple(self.natives[0].statements), previous)
            new_connection.execute("SELECT fresh").close()

    def test_body_exception_identity_survives_and_connection_is_discarded(self):
        owner, failure = self.owner(), ValueError("synthetic operation")
        with self.assertRaises(ValueError) as caught, self.borrow(owner):
            raise failure
        self.assertIs(caught.exception, failure)
        self.assertTrue(self.natives[0].closed)
        with self.borrow(owner):
            pass
        self.assertEqual(len(self.natives), 2)

    def test_caught_uncertain_uow_is_not_reused_even_if_native_is_idle(self):
        owner = self.owner()
        receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: False)
        with self.borrow(owner, cleanup_receipt=receipt):
            pass
        self.assertFalse(receipt.confirmed)
        self.assertTrue(self.natives[0].closed)
        self.assertNotIn("DISCARD ALL", self.natives[0].statements)
        with self.borrow(owner):
            pass
        self.assertEqual(len(self.natives), 2)

    def test_caught_read_rollback_uncertainty_without_uow_still_discards_native(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        owner = self.owner()
        receipt = self.module.PostgreSQLCleanupReceipt()
        with self.borrow(owner, cleanup_receipt=receipt) as connection:
            self.natives[0].rollback_error = RuntimeError("synthetic lost rollback reply")
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                postgresql_read_snapshot(connection),
            ):
                pass
        self.assertFalse(receipt.confirmed)
        self.assertTrue(self.natives[0].closed)
        self.assertNotIn("DISCARD ALL", self.natives[0].statements)
        with self.borrow(owner):
            pass
        self.assertEqual(len(self.natives), 2)

    def test_reset_failure_keeps_acknowledged_writer_result_but_fences_owner(self):
        owner = self.owner()
        with self.assertLogs(self.module.__name__, level="WARNING") as captured, self.borrow(owner):
            self.natives[0].reset_error = RuntimeError("synthetic private detail")
            result = "acknowledged"
        self.assertEqual(result, "acknowledged")
        self.assertTrue(self.natives[0].closed)
        self.assertEqual(owner.state().cleanup_failures, 1)
        self.assertNotIn("synthetic private detail", str(captured.output))
        with self.assertRaises(CoreStorageUnavailable):
            owner.close()

    def test_reset_failure_withholds_read_result_and_fences_owner(self):
        owner = self.owner()
        with (
            self.assertLogs(self.module.__name__, level="WARNING"),
            self.assertRaises(ConversationStorageError),
            self.borrow(owner, readonly=True),
        ):
            self.natives[0].reset_error = RuntimeError("synthetic private detail")
        self.assertEqual(owner.state().cleanup_failures, 1)

    def test_failed_cursor_cleanup_preserves_primary_exception(self):
        owner, primary = self.owner(), ValueError("synthetic operation")
        with (
            self.assertLogs(self.module.__name__, level="WARNING"),
            self.assertRaises(ValueError) as caught,
            self.borrow(owner) as connection,
        ):
            cursor = connection.execute("SELECT synthetic")
            self.natives[0].cursors[-1].close_error = RuntimeError("synthetic close")
            raise primary
        self.assertIs(caught.exception, primary)
        self.assertEqual(owner.state().cleanup_failures, 1)
        with self.assertRaises(TransactionScopeError):
            cursor.fetchone()

    def test_failed_retirement_still_revokes_cursor_before_return(self):
        owner = self.owner()

        def fail():
            raise RuntimeError("synthetic retirement")

        receipt = self.module.PostgreSQLCleanupReceipt(retirement=fail)
        with (
            self.assertLogs(self.module.__name__, level="WARNING"),
            self.borrow(owner, cleanup_receipt=receipt) as connection,
        ):
            cursor = connection.execute("SELECT synthetic")
        self.assertTrue(self.natives[0].cursors[-1].closed)
        with self.assertRaises(TransactionScopeError):
            cursor.fetchone()
        self.assertEqual(owner.state().cleanup_failures, 1)

    def test_failed_entry_with_unconfirmed_close_remains_accounted_and_fenced(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOpenCleanupError

        owner = self.owner()

        def configure(native):
            native.configure_error = RuntimeError("synthetic private configuration")
            native.close_error = RuntimeError("synthetic private closure")

        self.configure = configure
        with self.assertRaises(ConnectionOpenCleanupError) as caught, self.borrow(owner):
            self.fail("Failed opening yielded")
        self.assertNotIn("synthetic private", str(caught.exception))
        self.assertEqual((owner.state().owned, owner.state().failed_closures), (1, 1))
        with self.assertRaises(CoreStorageUnavailable):
            owner.close()

    def test_native_body_errors_remain_sanitized_under_reuse(self):
        owner = self.owner()
        with self.assertRaises(ConversationStorageError) as caught, self.borrow(owner):
            raise self.module.psycopg.OperationalError("synthetic private detail")
        self.assertNotIn("synthetic private detail", str(caught.exception))
        self.assertTrue(self.natives[0].closed)

    def test_unresettable_driver_callback_state_forces_discard(self):
        owner = self.owner()
        with self.borrow(owner) as connection:
            connection.add_notice_handler(lambda _: None)
        self.assertTrue(self.natives[0].closed)
        self.assertNotIn("DISCARD ALL", self.natives[0].statements)

    def test_discarded_idle_lease_confirms_only_after_successful_physical_close(self):
        for readonly in (False, True):
            with self.subTest(readonly=readonly):
                owner = self.owner()
                receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: True)
                with self.borrow(owner, readonly=readonly, cleanup_receipt=receipt) as connection:
                    native = connection.native_for_validation()
                    original_close = native.close

                    def close(receipt=receipt, original_close=original_close):
                        self.assertFalse(receipt.confirmed)
                        original_close()

                    native.close = close
                    connection.add_notice_handler(lambda _: None)
                    self.assertFalse(receipt.confirmed)
                self.assertTrue(receipt.confirmed)
                self.assertTrue(native.closed)
                self.assertEqual(native.close_calls, 1)
                self.assertEqual((owner.state().owned, owner.state().cleanup_failures), (0, 0))
                with self.assertRaises(TransactionScopeError):
                    connection.execute("SELECT expired")

    def test_discarded_lease_failed_physical_close_never_confirms_completion(self):
        for readonly, reports_closed in (
            (False, False),
            (True, False),
            (False, True),
            (True, True),
        ):
            with self.subTest(readonly=readonly, reports_closed=reports_closed):
                owner = self.owner()
                receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: True)
                expected = (
                    self.assertRaises(ConversationStorageError) if readonly else nullcontext()
                )
                with (
                    self.assertLogs(self.module.__name__, level="WARNING"),
                    expected,
                    self.borrow(owner, readonly=readonly, cleanup_receipt=receipt) as connection,
                ):
                    connection.add_notice_handler(lambda _: None)
                    native = self.natives[-1]
                    if reports_closed:

                        def close(native=native):
                            native.closed = True
                            raise OSError("synthetic close failure after native closed")

                        native.close = close
                    else:
                        native.close_error = OSError("synthetic close failure")
                self.assertFalse(receipt.confirmed)
                self.assertEqual(owner.state().failed_closures, 1)
                self.assertEqual(owner.state().cleanup_failures, 1)
                with self.assertRaises(CoreStorageUnavailable):
                    owner.close()

    def test_unresettable_driver_attribute_forces_discard(self):
        owner = self.owner()
        with self.borrow(owner) as connection:
            connection.prepare_threshold = 77
        self.assertTrue(self.natives[0].closed)
        self.assertNotIn("DISCARD ALL", self.natives[0].statements)

    def test_confirmation_uses_distinct_native_and_releases_each_borrow(self):
        owner = self.owner()
        with (
            self.borrow(owner),
            self.borrow(owner, readonly=True),
            self.borrow(owner, readonly=True, confirmation=True),
        ):
            self.assertEqual(owner.state().active, 3)
        self.assertEqual((len(self.natives), owner.state().active), (3, 0))
        with self.borrow(owner, readonly=True, confirmation=True):
            self.assertEqual(owner.state().active, 1)
        self.assertEqual(len(self.natives), 3)

    def test_explicit_standalone_path_closes_after_each_operation(self):
        owner = self.owner()
        for _ in range(2):
            with self.module.runtime_connection(owner.destination):
                pass
        self.assertEqual(len(self.natives), 2)
        self.assertTrue(all(native.closed for native in self.natives))
        self.assertTrue(all("prepare_threshold" not in options for options in self.options))
        self.assertEqual(owner.state().owned, 0)

    def test_standalone_retirement_failure_preserves_primary_exception(self):
        owner, primary = self.owner(), ValueError("synthetic operation")

        def fail():
            raise RuntimeError("synthetic retirement")

        receipt = self.module.PostgreSQLCleanupReceipt(retirement=fail)
        with (
            self.assertRaises(ValueError) as caught,
            self.module.runtime_connection(owner.destination, cleanup_receipt=receipt),
        ):
            raise primary
        self.assertIs(caught.exception, primary)
        self.assertTrue(self.natives[0].closed)

    def test_standalone_recovery_read_ignores_ambient_handled_exception(self):
        owner = self.owner()
        receipt = self.module.PostgreSQLCleanupReceipt(retirement=lambda: True)
        try:
            raise RuntimeError("synthetic outer failure")
        except RuntimeError:
            with self.module.runtime_connection(
                owner.destination, readonly=True, cleanup_receipt=receipt
            ):
                pass
            self.assertTrue(receipt.confirmed)
            self.assertTrue(receipt.disposal_confirmed)
        self.assertTrue(self.natives[0].closed)

    def test_standalone_recovery_retirement_failure_is_not_an_ambient_failure_note(self):
        owner = self.owner()

        def fail():
            raise RuntimeError("synthetic retirement failure")

        receipt = self.module.PostgreSQLCleanupReceipt(retirement=fail)
        try:
            raise RuntimeError("synthetic outer failure")
        except RuntimeError as ambient:
            with (
                self.assertLogs(self.module.__name__, level="WARNING"),
                self.assertRaises(ConversationStorageError),
                self.module.runtime_connection(
                    owner.destination, readonly=True, cleanup_receipt=receipt
                ),
            ):
                pass
            self.assertFalse(receipt.confirmed)
            self.assertFalse(hasattr(ambient, "__notes__"))
        self.assertTrue(self.natives[0].closed)

    def test_standalone_read_withholds_result_when_physical_close_is_unconfirmed(self):
        owner = self.owner()
        with (
            self.assertLogs(self.module.__name__, level="WARNING"),
            self.assertRaises(ConversationStorageError),
            self.module.runtime_connection(owner.destination, readonly=True),
        ):
            self.natives[0].close_error = RuntimeError("synthetic native closure")
