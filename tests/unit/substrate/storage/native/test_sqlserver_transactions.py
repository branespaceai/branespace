"""Control-flow checks using explicit native facts; these are not native SQL proof."""

import importlib.util
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerConnectionSetupTests(unittest.TestCase):
    def test_owned_cursor_consumes_late_results_and_reports_a_late_error(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection

        for failed in (False, True):
            with self.subTest(failed=failed):
                cursor, transport = Mock(), Mock()
                transport.cursor.return_value = cursor
                cursor.nextset.side_effect = (
                    True,
                    OSError("synthetic late failure") if failed else None,
                )
                connection = SQLServerConnection(transport, None)
                with (
                    self.assertRaises(OSError) if failed else nullcontext(),
                    connection._cursor() as active,
                ):
                    active.execute()
                self.assertEqual(cursor.nextset.call_count, 2)
                self.assertEqual(connection._execution_failures, int(failed))
                self.assertEqual(connection._cursor_count, 0)
                cursor.close.assert_called_once()

    def test_owned_cursor_reports_execution_and_cleanup_failures(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection

        for failure in ("open", "execute", "fetch", "close"):
            with self.subTest(failure=failure):
                cursor, transport = Mock(), Mock()
                cursor.nextset.return_value = None
                transport.cursor.return_value = cursor
                target = transport.cursor if failure == "open" else getattr(cursor, failure)
                target.side_effect = OSError("synthetic native failure")
                connection = SQLServerConnection(transport, None)
                with self.assertRaises(OSError), connection._cursor() as active:
                    active.execute()
                    active.fetch()
                self.assertEqual(connection._execution_failures, 1)
                self.assertEqual(connection._cursor_count, 0)
                self.assertEqual(connection._cursor_failed, failure == "close")

    def test_owned_lease_selects_history_batch_but_custom_reader_does_not(self):
        from threading import get_ident

        from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
            HistoryDependencies,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionLease
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection
        from branespace.data_layer.sqlserver.tools.authorization_ceremonies import (
            SQLServerAuthorizationCeremonyStore,
        )
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        native = SQLServerConnection(SimpleNamespace(), SimpleNamespace())
        lease = ConnectionLease(
            None,
            SimpleNamespace(thread=get_ident()),
            SimpleNamespace(connection=native, observation_exposed=False),
        )
        connection = LeaseConnection(lease)
        transactions = SQLServerUnitOfWork(connection)
        journal = SQLServerAuthorizationCeremonyStore(
            connection,
            transactions=transactions,
            require_parents_current=lambda *_: None,
            require_presenter_decision=lambda *_: None,
            require_coordinator_start=lambda *_: None,
        )
        # Local eligibility only; native snapshot proof remains in this exact
        # existing UOW call and is covered by the portable native fixture.
        with patch.object(SQLServerUnitOfWork, "require_readable") as readable:
            self.assertIs(type(journal._history_dependencies(())), HistoryDependencies)
            readable.assert_called_once_with(connection)
            with patch.object(journal, "_reservation", return_value=None):
                self.assertIs(journal._history_dependencies(()), journal)
            with patch.object(journal._projection, "_read", return_value=()):
                self.assertIs(journal._history_dependencies(()), journal)

    def test_session_setup_consumes_every_completion_in_one_dispatch(self):
        from branespace.data_layer.sqlserver.database.connection import _configure_session

        cursor = Mock(description=None)
        cursor.nextset.side_effect = (True, True, None)
        _configure_session(SimpleNamespace(cursor=lambda: cursor))
        cursor.execute.assert_called_once()
        self.assertEqual(cursor.nextset.call_count, 3)
        cursor.close.assert_called_once()

    def test_late_setup_error_prevents_connection_release_and_closes_native_handle(self):
        from branespace.data_layer.sqlserver.database import connection
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        cursor = Mock(description=None)
        cursor.nextset.side_effect = (True, OSError("synthetic late setup failure"))
        native = Mock()
        native.cursor.return_value = cursor
        native.getinfo.return_value = "18.6"
        destination = SimpleNamespace(
            host="localhost",
            port=1433,
            database="fixture",
            user="runtime",
            password=lambda: "synthetic-fixture-password",
            local_tcp=True,
            tls_server_name=None,
        )
        with (
            patch.object(connection.pyodbc, "connect", return_value=native),
            patch.object(connection, "row") as read,
            self.assertRaises(ConversationStorageError),
            connection.open_connection(destination),
        ):
            self.fail("Connection was exposed before session setup completed")
        read.assert_not_called()
        cursor.close.assert_called_once()
        native.close.assert_called_once()

    def test_unexpected_setup_rows_are_rejected_and_cursor_is_closed(self):
        from branespace.data_layer.sqlserver.database.connection import _configure_session
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        cursor = Mock(description=(("unexpected",),))
        with self.assertRaises(ConversationStorageError):
            _configure_session(SimpleNamespace(cursor=lambda: cursor))
        cursor.close.assert_called_once()


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerTransactionIdentityTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        self.module = unit_of_work
        self.connection = SimpleNamespace(autocommit=True)
        self.native = dict(
            transaction_id=0,
            nesting=0,
            state=0,
            isolation=2,
            value=0,
            writes=0,
            database_id=5,
            user_id=2,
            login_sid=b"runtime",
            namespace="core",
        )
        self.statements = []
        self.reads = []
        self.enterContext(patch.object(unit_of_work, "execute", self.execute))
        self.enterContext(patch.object(unit_of_work, "row", self.row))
        self.enterContext(patch.object(unit_of_work, "admit_core_write"))
        self.owner = unit_of_work.SQLServerUnitOfWork(self.connection)
        self.enterContext(
            patch.object(
                self.owner,
                "_acquire_writer_gate",
                side_effect=lambda **_: dict(self.native, namespace="core"),
            )
        )
        self.enterContext(patch.object(self.owner, "_validate_deferred_references"))

    def execute(self, connection, statement, *args, **kwargs):
        self.assertIs(connection, self.connection)
        self.statements.append(statement)
        if statement == "BEGIN TRANSACTION":
            self.native["transaction_id"] += 1
            self.native.update(nesting=1, state=1)
        elif statement.startswith("SET TRANSACTION ISOLATION LEVEL"):
            self.native["isolation"] = 5 if statement.endswith("SNAPSHOT") else 2
        elif statement in ("IF @@TRANCOUNT>0 ROLLBACK TRANSACTION", "COMMIT TRANSACTION"):
            self.native.update(nesting=0, state=0)

    def row(self, connection, statement, *args, **kwargs):
        self.assertIs(connection, self.connection)
        self.reads.append(statement)
        if statement.startswith("SELECT TOP(1) phase FROM managed_namespace_history"):
            return {"phase": "ready"}
        return dict(self.native)

    def use_owned_connection(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection

        self.connection = SQLServerConnection(SimpleNamespace(autocommit=True), None)
        self.owner._connection = self.owner._owned_connection = self.connection

    def test_owned_writer_helpers_are_local_after_writes(self):
        self.use_owned_connection()
        with self.owner.transaction() as scope:
            self.native["value"] += 1
            self.reads.clear()
            for _ in range(20):
                self.owner.require_active(scope)
                self.owner.require_readable(self.connection)
                self.owner.require_writable(self.connection)
            self.assertEqual(self.reads, [])
        self.assertEqual(scope.outcome, "committed")

    def test_reported_native_error_requires_one_new_identity_check(self):
        self.use_owned_connection()
        with self.owner.transaction() as scope:
            self.connection._execution_failures += 1
            self.reads.clear()
            for _ in range(20):
                self.owner.require_active(scope)
            self.assertEqual(len(self.reads), 1)
        self.assertEqual(scope.outcome, "committed")

    def test_caught_native_abort_prevents_a_following_owned_operation(self):
        self.use_owned_connection()
        rejected = False
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.native.update(nesting=0, state=0)
            self.connection._execution_failures += 1
            try:
                self.owner.require_writable(self.connection)
            except TransactionScopeError:
                rejected = True
            raise ValueError("caller caught native failure")
        self.assertTrue(rejected)
        self.assertEqual(scope.outcome, "unknown")
        self.assert_retired()

    def test_raw_handle_exposure_cannot_reuse_local_writer_identity(self):
        self.use_owned_connection()
        rejected = False
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.connection._raw_exposed = True
            self.replace_native_transaction()
            try:
                self.owner.require_active(scope)
            except TransactionScopeError:
                rejected = True
                raise
        self.assertTrue(rejected)
        self.assertEqual(scope.outcome, "unknown")

    def test_owned_writer_exit_still_detects_unreported_replacement(self):
        self.use_owned_connection()
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.replace_native_transaction()
        self.assertEqual(scope.outcome, "unknown")
        self.assert_retired()

    def fixed_phase(self, scope):
        from branespace.data_layer.common.authorization_journal.phase.closed import (
            _FACTORY,
            ClosedRefreshPhase,
        )

        session = SimpleNamespace(transactions=self.owner, _connection=self.connection)
        phase = ClosedRefreshPhase(_FACTORY, session, scope, None, "sqlserver")
        self.owner._storage_phase = phase
        return phase

    def close_phase(self, phase):
        self.owner._storage_phase = None
        phase.close()

    def observed_phase(self, *, writer=True, acquire=None):
        from uuid import uuid4

        from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationSession,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        observation = CurrentStorageObservation(
            history,
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )
        session = SimpleNamespace(
            transactions=self.owner,
            _connection=self.connection,
            _expected_revision=None,
            _expected_history=history,
            _require_read_participants=Mock(),
            _idle_proof=None,
        )

        def acquire_current(scope):
            if acquire is not None:
                acquire(session)
            return observation, "facts"

        return SQLServerConversationSession.observation_phase(
            session,
            acquire_current,
            lambda cursor: observation,
            writer=writer,
        )

    def test_acquisition_getters_share_the_already_checked_native_owner(self):
        def acquire(session):
            self.reads.clear()
            for _ in range(20):
                with self.owner.coherent_read():
                    self.owner.require_readable(self.connection)
            self.assertEqual(self.reads, [])
            self.assertIsNone(self.owner._storage_phase)

        for writer in (False, True):
            with (
                self.subTest(writer=writer),
                self.protected_reader(),
                patch.object(self.module, "change_tracking_eligible", return_value=True),
                self.observed_phase(writer=writer, acquire=acquire),
            ):
                self.assertEqual(
                    len(self.reads), 1, "acquisition must still confirm its native witness"
                )
            self.assertIsNone(getattr(self.owner, "_read_acquisition", None))

    def test_acquisition_native_changes_cannot_release_even_successful_getters(self):
        initial = dict(self.native)
        for writer in (False, True):
            for changed in (
                "transaction_id",
                "value" if writer else "writes",
                "database_id",
                "user_id",
            ):

                def acquire(session, *, changed=changed):
                    self.native[changed] += 1
                    self.owner.require_readable(self.connection)

                with self.subTest(writer=writer, changed=changed):
                    self.native.update(initial)
                    self.owner = self.module.SQLServerUnitOfWork(self.connection)
                    error = (
                        TransactionRollbackOutcomeUnknownError
                        if writer and changed == "transaction_id"
                        else TransactionScopeError
                    )
                    with (
                        self.protected_reader(),
                        patch.object(
                            self.owner,
                            "_acquire_writer_gate",
                            side_effect=lambda **_: dict(self.native),
                        ),
                        patch.object(self.module, "change_tracking_eligible", return_value=True),
                        self.assertRaises(error),
                        self.observed_phase(writer=writer, acquire=acquire),
                    ):
                        self.fail("A changed acquisition released its facts")
                    if not writer:
                        self.assertTrue(self.owner._read_retired)
                    self.assertIsNone(self.owner._scope)
                    self.assertIsNone(self.owner._storage_phase)
                    self.assertIsNone(getattr(self.owner, "_read_acquisition", None))

    def test_acquisition_getters_reject_a_foreign_local_owner_without_querying(self):
        def acquire(session):
            self.reads.clear()
            with (
                patch.object(session, "_connection", object()),
                self.assertRaises(TransactionScopeError),
            ):
                self.owner.require_readable(self.connection)
            self.assertEqual(self.reads, [])

        with (
            self.protected_reader(),
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionScopeError),
            self.observed_phase(writer=False, acquire=acquire),
        ):
            self.fail("An acquisition with a replaced owner released its facts")
        self.assertIsNone(getattr(self.owner, "_read_acquisition", None))

    def test_repository_reads_reuse_snapshot_but_callback_witnesses_stay_fresh(self):
        with (
            self.protected_reader(),
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase(writer=False),
        ):
            self.reads.clear()
            for _ in range(20):
                with self.owner.coherent_read():
                    self.owner.require_readable(self.connection)
            self.assertEqual(self.reads, [])
            phase = self.owner._storage_phase
            checkpoint = phase.checkpoint(None)
            self.assertEqual(len(self.reads), 1)
            phase.require_unchanged(None, checkpoint)
            self.assertEqual(len(self.reads), 2)

    def test_repository_reads_withhold_changed_native_snapshot_at_boundary(self):
        for changed in ("transaction_id", "writes", "database_id", "user_id"):
            with self.subTest(changed=changed):
                self.owner = self.module.SQLServerUnitOfWork(self.connection)
                with (
                    self.protected_reader(),
                    patch.object(self.module, "change_tracking_eligible", return_value=True),
                    self.assertRaises(TransactionScopeError),
                    self.observed_phase(writer=False),
                ):
                    phase = self.owner._storage_phase
                    checkpoint = phase.checkpoint(None)
                    self.native[changed] += 1
                    with self.owner.coherent_read():
                        self.owner.require_readable(self.connection)
                    phase.require_unchanged(None, checkpoint)
                self.assertTrue(self.owner._read_retired)

    def test_repository_reads_reject_foreign_local_owner_without_native_query(self):
        with (
            self.protected_reader(),
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionScopeError),
            self.observed_phase(writer=False),
        ):
            phase = self.owner._storage_phase
            self.reads.clear()
            phase.session.transactions = object()
            try:
                with self.assertRaises(TransactionScopeError):
                    self.owner.require_readable(self.connection)
            finally:
                phase.session.transactions = self.owner
            self.assertEqual(self.reads, [])
        self.assertTrue(self.owner._read_retired)

    def test_observed_getters_check_local_lifetime_without_native_queries(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, facts),
        ):
            self.assertEqual(facts, "facts")
            self.reads.clear()
            for _ in range(20):
                self.owner._storage_phase.require_scope(scope)
                with self.owner.coherent_read():
                    self.owner.require_readable(self.connection)
            self.assertEqual(self.reads, [])
            with self.assertRaises(TransactionScopeError):
                self.owner.require_readable(object())
            self.assertEqual(self.reads, [])
            # A generic caller still gets a fresh native identity check.
            self.owner.require_active(scope)
            self.assertEqual(len(self.reads), 1)

    def test_observed_getters_cannot_release_facts_after_native_replacement(self):
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionOutcomeUnknownError),
            self.observed_phase() as (scope, facts),
        ):
            self.replace_native_transaction()
            # Pure getters grant no effect authority; exit must reject the
            # changed native transaction before the phase result is released.
            self.owner._storage_phase.require_scope(scope)
            with self.owner.coherent_read():
                self.owner.require_readable(self.connection)
        self.assert_retired()

    def test_observed_getters_reject_local_owner_replacement_without_querying(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, facts),
        ):
            phase = self.owner._storage_phase
            self.reads.clear()
            self.owner._scope = None
            try:
                with self.assertRaises(TransactionScopeError):
                    phase.require_scope(scope)
            finally:
                self.owner._scope = scope
            self.assertEqual(self.reads, [])

    def test_fixed_getters_share_local_lifetime_but_confirmation_and_generic_calls_do_not(self):
        with self.owner.transaction() as scope:
            phase = self.fixed_phase(scope)
            try:
                self.reads.clear()
                for _ in range(5):
                    self.owner.require_writable(self.connection)
                    phase.require_scope(scope)
                self.assertEqual(self.reads, [])
                phase._exit_owner.suspend()
                self.owner.require_active(scope)
                self.assertEqual(len(self.reads), 1)
                phase._exit_owner.resume()
                self.owner.require_active(scope)
                self.assertEqual(len(self.reads), 1)
            finally:
                self.close_phase(phase)
            self.owner.require_active(scope)
            self.assertEqual(len(self.reads), 2)

    def test_warm_writer_checks_use_one_fresh_native_observation_each(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.owner.transaction() as scope,
        ):
            self.assertTrue(self.owner.pristine_writer(scope))
            self.reads.clear()
            self.assertTrue(self.owner.pristine_writer(scope))
            self.assertEqual(len(self.reads), 1)
            checkpoint = self.owner.phase_checkpoint(scope)
            self.assertEqual(len(self.reads), 2)
            self.owner.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(len(self.reads), 3)
            self.native["value"] += 1
            self.assertFalse(self.owner.pristine_writer(scope))
            self.assertEqual(len(self.reads), 4)

    def source_journal(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
            AuthorizationCeremonyJournal,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.owner import (
            CurrentCeremonyProjection,
        )

        journal = AuthorizationCeremonyJournal()
        journal._transactions, journal._db = self.owner, self.connection
        projection = object.__new__(CurrentCeremonyProjection)
        projection._journal, projection._dialect = journal, "sqlserver"
        projection._source_phase = self.owner._storage_phase
        journal._projection = projection
        return journal

    def test_fixed_source_command_shares_only_its_repository_lifetime(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            source_command,
        )

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, _),
        ):
            journal = self.source_journal()

            @source_command
            def fixed(journal, *, scope):
                self.reads.clear()
                for _ in range(20):
                    self.owner.require_writable(self.connection)
                self.assertEqual(self.reads, [])

                def participant():
                    self.assertTrue(self.owner._closed_writer_lifetime._suspended)
                    before = len(self.reads)
                    self.owner.require_active(scope)
                    self.assertEqual(len(self.reads), before + 1)

                journal._run_callback(scope, participant)
                self.assertEqual(len(self.reads), 3)
                self.owner.require_writable(self.connection)
                self.assertEqual(len(self.reads), 3)

            fixed(journal, scope=scope)
            self.assertEqual(len(self.reads), 4)  # Independent command exit.
            self.assertIsNone(self.owner._closed_writer_lifetime)
            self.assertIsNone(getattr(scope, "_closed_writer_exit", None))
            self.owner.require_active(scope)
            self.assertEqual(len(self.reads), 5)

    def test_fixed_source_command_replacement_in_callback_retains_unknown_outcome(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            source_command,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionOutcomeUnknownError),
            self.observed_phase() as (scope, _),
        ):
            journal = self.source_journal()

            @source_command
            def fixed(journal, *, scope):
                journal._run_callback(scope, self.replace_native_transaction)
                self.fail("A replaced transaction was accepted")

            fixed(journal, scope=scope)
        self.assertIsNone(self.owner._closed_writer_lifetime)
        self.assert_retired()

    def test_fixed_source_command_acknowledges_internal_writes_once_before_callback(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            source_command,
        )

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, _),
        ):
            journal = self.source_journal()
            phase = self.owner._storage_phase

            @source_command
            def fixed(journal, *, scope):
                self.reads.clear()
                for _ in range(20):
                    self.native["value"] += 1
                    phase.accept_owned_writes(scope)
                    phase.finish()
                self.assertEqual(self.reads, [])
                journal._run_callback(scope, lambda: None)
                self.assertEqual(len(self.reads), 2)
                self.native["value"] += 1
                phase.accept_owned_writes(scope)

            fixed(journal, scope=scope)
            self.assertEqual(len(self.reads), 3)
            self.assertIsNone(self.owner._closed_writer_lifetime)
            phase.finish()
            self.assertEqual(len(self.reads), 4)

    def test_fixed_source_command_failure_does_not_leak_its_lifetime(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            source_command,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, _),
        ):
            journal = self.source_journal()

            def failed_participant():
                raise ValueError("fixture")

            @source_command
            def fixed(journal, *, scope):
                journal._run_callback(scope, failed_participant)

            with self.assertRaises(AuthorizationCeremonyUnavailable) as rejected:
                fixed(journal, scope=scope)
            self.assertIsInstance(rejected.exception.__context__, ValueError)
            self.assertIsNone(self.owner._closed_writer_lifetime)
            self.assertIsNone(getattr(scope, "_closed_writer_exit", None))
            self.reads.clear()
            self.owner.require_active(scope)
            self.assertEqual(len(self.reads), 1)

    def test_opaque_source_arguments_keep_generic_native_checks(self):
        from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
            source_command,
        )

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.observed_phase() as (scope, _),
        ):
            journal = self.source_journal()

            class OpaqueValue:
                @property
                def payload(inner):
                    self.assertIsNone(getattr(self.owner, "_closed_writer_lifetime", None))
                    self.owner.require_active(scope)
                    return "opaque"

            @source_command
            def fixed(journal, *, scope, candidate):
                return candidate.payload

            self.reads.clear()
            self.assertEqual(fixed(journal, scope=scope, candidate=OpaqueValue()), "opaque")
            self.assertEqual(len(self.reads), 1)

    def test_observed_callback_boundaries_do_not_repeat_the_phase_owner_check(self):
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.owner.transaction() as scope,
        ):
            session = SimpleNamespace(transactions=self.owner, _connection=self.connection)

            def active():
                self.owner.require_active(scope)
                return True

            phase = StorageObservationPhase(
                session=session,
                scope=scope,
                observation=None,
                observe=self.owner._callback_witness,
                active=active,
            )
            self.owner._storage_phase = phase
            try:
                self.reads.clear()
                checkpoint = self.owner.phase_checkpoint(scope)
                self.assertEqual(len(self.reads), 1)
                self.owner.require_phase_unchanged(scope, checkpoint)
                self.assertEqual(len(self.reads), 2)
                self.owner.accept_phase_owned_writes(scope)
                self.assertEqual(len(self.reads), 3)
                # Savepoint rollback cannot hide participant writes from the
                # remaining fresh witness, even though the owner is unchanged.
                self.native["value"] += 1
                with self.assertRaises(TransactionScopeError):
                    self.owner.require_phase_unchanged(scope, checkpoint)
                self.assertEqual(len(self.reads), 4)
                phase.close()
                with self.assertRaises(TransactionScopeError):
                    self.owner.phase_checkpoint(scope)
                with self.assertRaises(TransactionScopeError):
                    self.owner.accept_phase_owned_writes(scope)
                self.assertEqual(len(self.reads), 4)
            finally:
                self.owner._storage_phase = None
                phase.close()

    def test_warm_writer_rejects_replaced_owner_and_does_not_reuse_metadata(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True) as audit,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.assertTrue(self.owner.pristine_writer(scope))
            self.assertEqual(audit.call_count, 1)
            self.replace_native_transaction()
            with self.assertRaises(TransactionScopeError):
                self.owner.pristine_writer(scope)
            self.assertEqual(audit.call_count, 1)
        self.assertEqual(scope.outcome, "unknown")
        self.assert_retired()

    def test_combined_phase_observation_rejects_changed_native_identity(self):
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            phase = StorageObservationPhase(
                session=SimpleNamespace(transactions=self.owner),
                scope=scope,
                observation=None,
                observe=self.owner._callback_witness,
                active=lambda: True,
            )
            self.owner._storage_phase = phase
            try:
                checkpoint = phase.checkpoint(scope)
                self.replace_native_transaction()
                with self.assertRaises(TransactionScopeError):
                    self.owner.require_phase_unchanged(scope, checkpoint)
                with self.assertRaises(TransactionScopeError):
                    self.owner.phase_checkpoint(scope)
            finally:
                self.close_phase(phase)
        self.assertEqual(scope.outcome, "unknown")
        self.assert_retired()

    def test_fixed_confirmation_counter_change_still_rolls_back_the_original_owner(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionScopeError),
            self.owner.transaction() as scope,
        ):
            phase = self.fixed_phase(scope)
            try:
                checkpoint = phase.checkpoint(scope)
                phase._exit_owner.suspend()
                # The trigger counter remains incremented after savepoint rollback.
                self.native["value"] += 1
                phase.require_unchanged(scope, checkpoint)
            finally:
                self.close_phase(phase)
        self.assertEqual(scope.outcome, "rolled_back")

    def test_fixed_confirmation_transaction_replacement_preserves_unknown_outcome(self):
        with (
            patch.object(self.module, "change_tracking_eligible", return_value=True),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            phase = self.fixed_phase(scope)
            try:
                checkpoint = phase.checkpoint(scope)
                phase._exit_owner.suspend()
                self.replace_native_transaction()
                phase.require_unchanged(scope, checkpoint)
            finally:
                self.close_phase(phase)
        self.assertEqual(scope.outcome, "unknown")
        self.assert_retired()

    def replace_native_transaction(self):
        self.execute(self.connection, "COMMIT TRANSACTION")
        self.execute(self.connection, "BEGIN TRANSACTION")

    def assert_retired(self):
        before = list(self.statements)
        with self.assertRaises(TransactionScopeError), self.owner.read_snapshot():
            self.fail("A retired read participant was reused")
        with self.assertRaises(TransactionScopeError), self.owner.transaction():
            self.fail("A retired writer participant was reused")
        self.assertEqual(before, self.statements)

    def test_doomed_original_transaction_preserves_confirmed_rollback(self):
        original = ValueError("ordinary statement failure")
        with self.assertRaises(ValueError) as raised, self.owner.transaction() as scope:
            self.native["state"] = -1
            raise original
        self.assertIs(raised.exception, original)
        self.assertEqual(scope.outcome, "rolled_back")
        self.owner.require_rolled_back(scope)
        self.assertEqual(self.native["nesting"], 0)
        self.assertFalse(self.owner._read_retired)

    def test_replacement_rollback_cannot_prove_original_writer_outcome(self):
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.replace_native_transaction()
            with self.assertRaises(TransactionScopeError):
                self.owner._callback_witness()
            raise ValueError("caller caught the first boundary error")
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.native["nesting"], 0)
        self.assert_retired()

    def test_replacement_without_callback_check_cannot_commit(self):
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.replace_native_transaction()
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.native["nesting"], 0)
        self.assert_retired()

    def test_read_body_error_cannot_hide_native_replacement(self):
        original = ValueError("body failed after replacement")
        with self.assertRaises(ValueError) as raised, self.owner.read_snapshot():
            self.replace_native_transaction()
            raise original
        self.assertIs(raised.exception, original)
        self.assertTrue(any("observation" in note for note in original.__notes__))
        self.assertEqual(self.native["nesting"], 0)
        self.assert_retired()

    def test_outer_handler_does_not_hide_snapshot_replacement_at_normal_exit(self):
        try:
            raise ValueError("Unrelated caller failure")
        except ValueError:
            with self.assertRaises(TransactionScopeError), self.owner.read_snapshot():
                self.replace_native_transaction()
        self.assertEqual(self.native["nesting"], 0)
        self.assert_retired()

    def test_snapshot_rejects_changed_database_or_principal_context(self):
        original = dict(self.native)
        for field, changed in (
            ("database_id", 9),
            ("user_id", 3),
            ("login_sid", b"other"),
            ("namespace", "other"),
        ):
            with self.subTest(field=field):
                self.native.update(original)
                owner = self.module.SQLServerUnitOfWork(self.connection)
                with self.assertRaises(TransactionScopeError), owner.read_snapshot():
                    self.native[field] = changed
                    owner.require_readable(self.connection)
                self.assertTrue(owner._read_retired)

    def test_ordinary_read_body_error_preserves_reusable_owner(self):
        original = ValueError("ordinary body error")
        with self.assertRaises(ValueError) as raised, self.owner.read_snapshot():
            raise original
        self.assertIs(raised.exception, original)
        with self.owner.read_snapshot():
            self.owner.require_readable(self.connection)

    def protected_reader(self):
        self.connection.destination = SimpleNamespace(namespace="core")
        self.native.update(initialization_mode="Shared", barrier_mode="Shared")
        return patch.object(
            self.module,
            "session_lock",
            side_effect=lambda connection, namespace, purpose, **kwargs: nullcontext(
                SimpleNamespace(key=purpose)
            ),
        )

    def test_protected_read_profile_is_scoped_and_generic_reads_still_audit(self):
        with (
            self.protected_reader(),
            patch.object(self.module, "change_tracking_eligible", return_value=True) as audit,
        ):
            for cycle in range(2):
                with self.owner.observed_read_snapshot():
                    first = self.owner._observation_witness()
                    self.assertIsNotNone(first)
                    self.reads.clear()
                    self.assertIs(self.owner._observation_witness(), first)
                    self.assertEqual(len(self.reads), 1)
                    self.assertEqual(audit.call_count, cycle + 1)
                self.assertIsNone(self.owner._read_profile)
                self.assertIsNone(self.owner._read_exclusion)
            with self.owner.read_snapshot():
                self.owner._observation_witness()
                self.owner._observation_witness()
            self.assertEqual(audit.call_count, 4)

    def test_protected_read_rejects_lost_lock_before_reusing_its_profile(self):
        for field in ("initialization_mode", "barrier_mode"):
            with (
                self.subTest(field=field),
                self.protected_reader(),
                patch.object(self.module, "change_tracking_eligible", return_value=True) as audit,
            ):
                owner = self.module.SQLServerUnitOfWork(self.connection)
                with self.assertRaises(TransactionScopeError), owner.observed_read_snapshot():
                    self.assertIsNotNone(owner._observation_witness())
                    self.native[field] = "NoLock"
                    owner._observation_witness()
                self.assertEqual(audit.call_count, 1)
                self.assertTrue(owner._read_retired)
                self.assertIsNone(owner._read_profile)

    def test_protected_read_never_admits_an_ineligible_profile(self):
        with (
            self.protected_reader(),
            patch.object(self.module, "change_tracking_eligible", return_value=False),
            self.owner.observed_read_snapshot(),
        ):
            self.assertIsNone(self.owner._observation_witness())
