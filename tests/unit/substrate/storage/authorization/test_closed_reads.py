"""Closed read lifetimes cannot inherit a previously exposed native transport."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.authorization_journal.phase.acquisition import (
    RefreshPhaseConfirmation,
    RefreshPhaseReader,
)
from branespace.data_layer.authorization_journal.phase.components import components
from branespace.data_layer.authorization_journal.phase.ownership import (
    LogicalRefreshSession,
    pinned_provider,
)
from branespace.data_layer.oracle.extensions.preparation_changes import (
    OracleProfilePreparationChangeReader,
)
from branespace.data_layer.oracle.transactions import fixed_reads, refresh_reads
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.data_layer.transactions.phase import DeferredStorageSession
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    ReadRefreshCurrent,
)


class AdapterVisitCheckpointTests(unittest.TestCase):
    """Read segments borrow a native check; explicit boundaries still decide."""

    def setUp(self):
        from .test_phase import NativePhaseWitnessTests

        NativePhaseWitnessTests.setUp(self)

    def phase(self, **options):
        from .test_phase import NativePhaseWitnessTests

        return NativePhaseWitnessTests.phase(self, **options)

    def test_fixed_read_hits_do_not_issue_native_witnesses_in_any_scope(self):
        for writer in (False, True):
            with self.subTest(writer=writer):
                self.witness.reset_mock()
                with self.phase(writer=writer):
                    phase = self.transactions._storage_phase
                    initial = phase.read_checkpoint(phase.scope)
                    epoch = phase.clock_segment()
                    read = Mock(return_value=("canonical", self.version))
                    before = self.witness.call_count
                    for _ in range(50):
                        self.assertEqual(
                            phase._read_records.read("same", read), ("canonical", self.version)
                        )
                        phase.require_read_unchanged(phase.scope, initial)
                        self.assertEqual(phase.clock_segment(), epoch)
                    self.assertEqual(self.witness.call_count, before)
                    read.assert_called_once_with()
                self.assertEqual(self.witness.call_count, 4 if writer else 3)

    def test_callbacks_end_counter_segment_and_mutation_refuses_next_native_check(self):
        with self.assertRaises(TransactionScopeError), self.phase():
            phase = self.transactions._storage_phase
            segment = phase.clock_segment()
            before = phase.checkpoint(self.scope)
            self.assertNotEqual(phase.clock_segment(), segment)
            segment = phase.clock_segment()
            phase.require_unchanged(self.scope, before)
            self.assertNotEqual(phase.clock_segment(), segment)
            self.version += 1  # Outside-adapter callback changed this transaction.
            with self.assertRaises(TransactionScopeError):
                phase.require_unchanged(self.scope, before)

    def test_known_fragments_invalidate_records_without_interval_or_acknowledgment(self):
        from branespace.data_layer.transactions.observations import prompt_domain_command

        for failed in (False, True):
            with (
                self.subTest(failed=failed),
                self.assertRaises(TransactionScopeError),
                self.phase(),
            ):
                phase = self.transactions._storage_phase
                read = Mock(side_effect=lambda: self.version)
                phase._read_records.read("fact", read)
                accepted, native_reads = phase._accepted, self.witness.call_count
                try:
                    with prompt_domain_command(self.transactions, preserved=()):
                        self.version += 1
                        if failed:
                            raise ValueError("failed local fragment")
                except ValueError:
                    self.assertTrue(failed)
                self.assertEqual(phase._read_records.read("fact", read), self.version)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(phase._accepted, accepted)
                self.assertEqual(self.witness.call_count, native_reads)
                self.assertGreater(phase._write_epoch, 0)

    def test_failed_local_mutation_stamp_cannot_revive_cached_checkpoint(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.data_layer.transactions.admission_rows import refresh_local_checkpoint

        transactions = object.__new__(SQLiteUnitOfWork)
        transactions._phase_guard = object()
        phase = SimpleNamespace(
            session=SimpleNamespace(transactions=transactions),
            _record_checkpoint=(1, "owner"),
            _read_records=Mock(),
            _observe=Mock(side_effect=OSError("lost local custody")),
        )
        with self.assertRaises(OSError):
            refresh_local_checkpoint(phase)
        self.assertIsNone(phase._record_checkpoint)
        phase._read_records.invalidate.assert_called_once_with()
        phase._observe.reset_mock(side_effect=True)
        phase._observe.return_value = (1, "owner")
        refresh_local_checkpoint(phase)
        phase._observe.assert_not_called()

    def test_open_writer_uses_native_memo_while_exact_fixed_reader_keeps_its_loan(self):
        from branespace.data_layer.transactions.admission_rows import phase_record_observations
        from branespace.data_layer.transactions.observations import TransactionObservations

        class Owner:
            changed, calls = False, 0

            def _observation_witness(self):
                self.calls += 1
                return None if self.changed else self

        owner = Owner()
        native = owner.observations = TransactionObservations(owner._observation_witness)
        borrowed = TransactionObservations(lambda: "closed native segment")
        phase = SimpleNamespace(
            session=SimpleNamespace(transactions=owner),
            scope=object(),
            _repository_write_depth=0,
            _read_records=borrowed,
            _fixed_graph_records=None,
        )
        owner._scope = phase.scope
        with (
            patch(
                "branespace.data_layer.transactions.phase._active_command_owner", return_value=None
            ),
            patch(
                "branespace.data_layer.transactions.observations.fixed_writer_reads_excluded",
                return_value=True,
            ) as excluded,
        ):
            self.assertIs(phase_record_observations(phase), native)
            self.assertEqual(native.read("row", lambda: "before"), "before")
            owner.changed = True
            self.assertEqual(phase_record_observations(phase).read("row", lambda: "after"), "after")
            excluded.return_value = False
            self.assertIsNone(phase_record_observations(phase))
            phase._fixed_graph_records = owner.observations = borrowed
            calls, acquire = owner.calls, Mock(return_value="fixed")
            for _ in range(5):
                self.assertEqual(phase_record_observations(phase).read("row", acquire), "fixed")
            self.assertEqual(owner.calls, calls)
            acquire.assert_called_once_with()
            owner.observations = native
            with self.assertRaises(TransactionScopeError):
                phase_record_observations(phase)

    def test_owned_write_refreshes_checkpoint_and_closure_prevents_reuse(self):
        with self.phase():
            phase = self.transactions._storage_phase
            before, segment = phase.read_checkpoint(self.scope), phase.clock_segment()
            self.version += 1
            phase.accept_owned_writes(self.scope)
            self.assertNotEqual(phase.read_checkpoint(self.scope), before)
            self.assertNotEqual(phase.clock_segment(), segment)
        with self.assertRaises(TransactionScopeError):
            phase.clock_segment()
        with self.assertRaises(TransactionScopeError):
            phase.read_checkpoint(self.scope)

    def test_fixed_fragment_hands_each_fresh_witness_to_the_next_owner_once(self):
        from branespace.data_layer.transactions.admission_rows import repository_write
        from branespace.data_layer.transactions.observations import _PromptWriteInterval

        for substitute in (False, True):
            with self.subTest(substitute=substitute), self.phase():
                phase = self.transactions._storage_phase
                tracked = object.__new__(_PromptWriteInterval)
                tracked.session, tracked.transactions, tracked.scope = (
                    self.session,
                    self.transactions,
                    self.scope,
                )
                tracked.dialect, tracked.depth, tracked.safe = "oracle", 0, True
                tracked.entry_pending = False
                tracked.preserved, tracked.fragments, tracked.last = (
                    frozenset({"authorization"}),
                    [],
                    self.version,
                )
                self.transactions._prompt_write_interval = tracked
                self.transactions.accept_phase_owned_writes = lambda scope, phase=phase: (
                    phase.accept_owned_writes(scope)
                )
                store = SimpleNamespace(
                    _transactions=self.transactions, _connection=self.session._connection
                )
                original = self.witness.call_count
                with (
                    patch.object(tracked, "enter", wraps=tracked.enter)
                    if substitute
                    else nullcontext(),
                    repository_write(store, self.scope, prompt_unchanged=("authorization",)),
                ):
                    self.version += 1
                # An original fixed fragment checks once before and once after.
                # A supplied interval keeps its conservative separate checks.
                self.assertEqual(self.witness.call_count - original, 4 if substitute else 2)
                self.assertEqual(phase.read_checkpoint(self.scope), (phase, self.version))
                self.assertEqual(tracked.last, self.version)
                self.assertEqual(tracked.depth, 0)
            self.transactions._prompt_write_interval = None

    def test_failed_fragment_does_not_acknowledge_its_returned_write_witness(self):
        from branespace.data_layer.transactions.admission_rows import repository_write
        from branespace.data_layer.transactions.observations import _PromptWriteInterval

        with self.assertRaises(TransactionScopeError), self.phase():
            phase = self.transactions._storage_phase
            tracked = object.__new__(_PromptWriteInterval)
            tracked.session, tracked.transactions, tracked.scope = (
                self.session,
                self.transactions,
                self.scope,
            )
            tracked.dialect, tracked.depth, tracked.safe = "oracle", 0, True
            tracked.entry_pending = False
            tracked.preserved, tracked.fragments, tracked.last = frozenset(), [], self.version
            self.transactions._prompt_write_interval = tracked
            before = phase._accepted
            store = SimpleNamespace(
                _transactions=self.transactions, _connection=self.session._connection
            )
            with self.assertRaises(ValueError), repository_write(store, self.scope):
                self.version += 1
                raise ValueError("failed owned fragment")
            self.assertEqual(phase._accepted, before)
            self.assertFalse(tracked.safe)
        self.transactions._prompt_write_interval = None

    def test_failed_or_replaced_native_owner_never_lends_previous_read_checkpoint(self):
        with self.phase():
            phase = self.transactions._storage_phase
            checkpoint = phase.read_checkpoint(self.scope)
            for owner, attribute in (
                (self.transactions, "_connection"),
                (self.transactions, "_scope"),
                (self.session, "transactions"),
            ):
                with (
                    patch.object(owner, attribute, object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    phase.require_read_unchanged(self.scope, checkpoint)
            with (
                patch.object(phase, "_observe", side_effect=OSError("lost native owner")),
                self.assertRaises(OSError),
            ):
                phase.checkpoint(self.scope)
            with self.assertRaises(TransactionScopeError):
                phase.clock_segment()
            # Only an explicit fresh native boundary can establish another cut.
            self.assertEqual(phase.checkpoint(self.scope), checkpoint)


class OracleVisitContextWitnessTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import MagicMock

        self.values = dict(
            identity="native-tx",
            step=1,
            principal="RUNTIME",
            namespace="CORE",
            current_user="RUNTIME",
            roles=0,
        )
        self.cursor = MagicMock()
        self.cursor.__enter__.return_value = self.cursor
        self.cursor.var.side_effect = lambda *_args, **_options: SimpleNamespace(
            getvalue=lambda: None
        )

        def execute(_sql, bindings):
            for name, value in self.values.items():
                bindings[name].getvalue = lambda value=value: value

        self.cursor.execute.side_effect = execute
        self.connection = SimpleNamespace(
            cursor=lambda: self.cursor, autocommit=False, transaction_in_progress=True
        )
        self.transactions = OracleUnitOfWork(self.connection)

    def test_entry_check_is_lent_only_to_the_exact_native_boundary(self):
        from functools import partial

        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope

        manager = self.transactions
        manager._reading, manager._read_token = True, (object(), ("native-tx", 1))
        self.assertIs(
            manager._phase_entry_witness(manager.read_snapshot, None), manager._read_token[0]
        )
        self.assertIs(
            manager._phase_entry_witness(lambda: manager.read_snapshot(), None), NotImplemented
        )
        manager._reading, manager._scope = False, _OracleScope(manager)
        manager._scope.native_transaction_id, manager._admission_step = "native-tx", 1
        self.assertEqual(
            manager._phase_entry_witness(manager.transaction, manager._scope), ("native-tx", 1)
        )
        self.assertEqual(
            manager._phase_entry_witness(
                partial(manager.transaction, defer_unstarted=True), manager._scope
            ),
            ("native-tx", 1),
        )
        with patch.object(manager, "transaction", wraps=manager.transaction):
            self.assertIs(
                manager._phase_entry_witness(manager.transaction, manager._scope), NotImplemented
            )
        self.cursor.execute.assert_not_called()

    def test_entry_check_uses_the_protected_clock_lock_witness(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.data_layer.transactions.observations import _PromptWriteInterval

        manager = self.transactions
        manager._scope = _OracleScope(manager)
        manager._scope.native_transaction_id, manager._admission_step = "native-tx", 1
        tracked = object.__new__(_PromptWriteInterval)
        tracked.session = SimpleNamespace(_connection=self.connection)
        tracked.transactions, tracked.scope, tracked.dialect = manager, manager._scope, "oracle"
        tracked.safe, tracked.depth, tracked.last = True, 0, ("native-tx", 2)
        manager._prompt_write_interval = tracked
        self.assertEqual(
            manager._phase_entry_witness(manager.transaction, manager._scope), tracked.last
        )
        tracked.depth = 1
        self.assertIs(
            manager._phase_entry_witness(manager.transaction, manager._scope), NotImplemented
        )
        self.cursor.execute.assert_not_called()

    def test_read_exit_receipt_is_one_use_and_refuses_a_replaced_owner(self):
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        manager = self.transactions
        for replace_owner in (False, True):
            manager._reading, manager._read_thread = True, get_ident()
            manager._read_token = object(), ("native-tx", 1)
            session = SimpleNamespace(transactions=manager, _connection=self.connection)
            phase = StorageObservationPhase(
                session=session,
                scope=None,
                observation=None,
                observe=lambda: manager._read_token[0],
                active=lambda: True,
            )
            manager._storage_phase = phase
            phase.finish()
            manager._seal_phase_read_exit(phase)
            phase.close()
            manager._storage_phase = None
            if replace_owner:
                with (
                    patch.object(manager, "_connection", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    manager._consume_phase_read_exit()
            else:
                self.assertTrue(manager._consume_phase_read_exit())
            self.assertFalse(manager._consume_phase_read_exit())
        self.cursor.execute.assert_not_called()

    def test_writer_witness_rejects_current_schema_user_or_role_drift(self):
        for field, value in (
            ("namespace", "OTHER"),
            ("principal", "OTHER"),
            ("current_user", "OTHER"),
        ):
            with self.subTest(field=field):
                self.transactions._visit_native_context = None
                original = self.values[field]
                self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
                self.values[field] = value
                self.assertIsNone(self.transactions._native_witness())
                self.values[field] = original
        self.transactions._visit_native_context = None
        self.values["roles"] = 1
        with patch(
            "branespace.data_layer.oracle.transactions.unit_of_work.rows",
            side_effect=[({"role": "ONE"},), ({"role": "TWO"},)],
        ):
            self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
            self.assertIsNone(self.transactions._native_witness())

    def test_read_witness_proves_existing_maintenance_locks(self):
        self.transactions._read_exclusion = (11, 12)
        self.assertEqual(
            self.transactions._native_witness(),
            ("native-tx", 1, ("RUNTIME", "CORE", "RUNTIME", ())),
        )
        statement, bindings = self.cursor.execute.call_args.args
        self.assertIn("DBMS_LOCK.CONVERT", statement)
        self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (11, 12))

    def test_writer_witness_proves_selected_lease_locks_and_rejects_lost_owner(self):
        self.connection._lease = lease = object()
        state = dict(active=True, thread=get_ident(), lease=lease, keys=(21, 22))
        self.transactions._structural_profile_owner = SimpleNamespace(
            _lifecycle_profile=True,
            _preparation={lease: state},
            destination=SimpleNamespace(user="RUNTIME", namespace="CORE"),
        )
        with patch(
            "branespace.data_layer.oracle.transactions.unit_of_work.LeaseConnection",
            SimpleNamespace,
        ):
            self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
            statement, bindings = self.cursor.execute.call_args.args
            self.assertIn("DBMS_LOCK.CONVERT", statement)
            self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (21, 22))
            state["active"] = False
            calls = self.cursor.execute.call_count
            self.assertIsNone(self.transactions._native_witness())
            self.assertEqual(self.cursor.execute.call_count, calls)


class OracleClosedReadLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.connection = SimpleNamespace(autocommit=False, transaction_in_progress=False)
        self.connection.rollback = Mock(side_effect=self.rolled_back)
        self.manager = OracleUnitOfWork(self.connection, readonly=True)
        self.manager._native_witness = Mock(side_effect=AssertionError("generic RPC executed"))
        self.execute = self.enterContext(patch.object(fixed_reads, "execute", self.begin))

    def begin(self, connection, statement):
        self.assertIs(connection, self.connection)
        self.assertEqual(statement, "SET TRANSACTION READ ONLY")
        connection.transaction_in_progress = True

    def rolled_back(self):
        self.connection.transaction_in_progress = False

    def test_fixed_snapshot_closes_before_result_and_performs_no_generic_witness(self):
        with fixed_reads._snapshot(self.manager):
            self.assertTrue(self.manager._reading)
        self.assertFalse(self.manager._reading)
        self.assertIsNone(self.manager._read_thread)
        self.assertIsNone(self.manager._read_token)
        self.assertFalse(self.connection.transaction_in_progress)
        self.connection.rollback.assert_called_once()
        self.manager._native_witness.assert_not_called()

    def test_early_end_or_owner_change_retires_participant_without_releasing_result(self):
        for change in ("transaction", "autocommit", "thread"):
            with self.subTest(change=change):
                manager = OracleUnitOfWork(self.connection, readonly=True)
                with self.assertRaises(TransactionScopeError), fixed_reads._snapshot(manager):
                    if change == "transaction":
                        self.connection.transaction_in_progress = False
                    elif change == "autocommit":
                        self.connection.autocommit = True
                    else:
                        manager._read_thread = -1
                self.connection.autocommit = False
                self.assertTrue(manager._observation_retired)
                self.assertFalse(manager._reading)
                with self.assertRaises(TransactionScopeError), fixed_reads._snapshot(manager):
                    self.fail("Retired owner was reused")

    def test_rollback_failure_withholds_result_and_marks_connection_nonreusable(self):
        self.connection.rollback.side_effect = RuntimeError("synthetic transport failure")
        with self.assertRaises(TransactionRollbackOutcomeUnknownError):
            with fixed_reads._snapshot(self.manager):
                pass
            self.fail("A result escaped failed cleanup")
        self.assertTrue(self.manager._uncertain)
        self.assertTrue(self.manager._observation_retired)
        self.assertFalse(self.manager._reading)

    def test_failed_begin_still_cleans_up_and_never_enters_body(self):
        with (
            patch.object(fixed_reads, "execute", side_effect=RuntimeError("lost begin reply")),
            self.assertRaises(RuntimeError),
            fixed_reads._snapshot(self.manager),
        ):
            self.fail("Failed begin admitted a read")
        self.connection.rollback.assert_called_once()
        self.assertTrue(self.manager._observation_retired)

    def test_arbitrary_owner_cannot_enter_the_fixed_operation(self):
        request = ReadRefreshCurrent(f"conn_{uuid4().hex}", OAUTH_AUTHORIZATION_PROFILE_ID)
        owner = DeferredStorageSession(Mock())
        for restricted in (False, True):
            owner._refresh_only = restricted
            with self.assertRaises(TransactionScopeError):
                refresh_reads.read_current(owner, request)
        self.connection.rollback.assert_not_called()

    def test_dedicated_owner_cannot_run_on_another_thread(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        owner = DeferredStorageSession(Mock())
        owner.restrict_to_oauth_refresh()
        request = ReadRefreshCurrent(f"conn_{uuid4().hex}", OAUTH_AUTHORIZATION_PROFILE_ID)
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(TransactionScopeError),
        ):
            executor.submit(owner.read_oauth_refresh_current, request).result()
        owner._session._require_read_participants.assert_not_called()
        other = DeferredStorageSession(Mock())
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(AuthorizationCeremonyUnavailable),
        ):
            executor.submit(owner.share_oauth_refresh_selectors, other).result()
        owner._session.oauth_refresh_reader.assert_not_called()
        other._session.oauth_refresh_reader.assert_not_called()


class SourceReadLifetimeTests(unittest.TestCase):
    def test_restricted_owners_never_expose_the_generic_writer(self):
        for restriction in (
            "restrict_to_oauth_resource",
            "restrict_to_oauth_refresh",
            "restrict_to_oauth_source_reads",
        ):
            session = Mock()
            owner = DeferredStorageSession(session)
            getattr(owner, restriction)()
            with (
                self.subTest(restriction=restriction),
                self.assertRaises(TransactionScopeError),
                owner.transaction(),
            ):
                self.fail("restricted owner exposed its native session")
            self.assertEqual(session.mock_calls, [])

    def test_resource_writer_never_exposes_generic_refresh_or_source_interfaces(self):
        session = Mock()
        owner = DeferredStorageSession(session)
        owner.restrict_to_oauth_resource()
        self.assertTrue(owner._resource_only)
        for factory in (
            owner.transaction,
            owner.admitted_read,
            owner.admitted_transaction,
            lambda: owner.observation_phase(Mock(), Mock()),
        ):
            with self.assertRaises(TransactionScopeError), factory():
                self.fail("resource writer exposed its native session")
        for action in (
            owner.restrict_to_oauth_refresh,
            owner.restrict_to_oauth_source_reads,
            lambda: owner.read_oauth_refresh_current(None),
            lambda: owner.execute_oauth_refresh_transition(None, environment=None, confirm=None),
            lambda: owner.share_oauth_refresh_selectors(DeferredStorageSession(Mock())),
            lambda: owner.read_oauth_source_current(operation_id=str(uuid4())),
        ):
            with self.assertRaises(TransactionScopeError):
                action()
        session.assert_not_called()
        self.assertEqual(session.mock_calls, [])

    def test_native_source_entry_rejects_generic_or_foreign_owner_before_transport(self):
        from branespace.data_layer.mysql.transactions import refresh_reads as mysql_reads
        from branespace.data_layer.sqlserver.transactions import refresh_reads as sqlserver_reads

        for module in (refresh_reads, mysql_reads, sqlserver_reads):
            with (
                self.subTest(module=module.__name__),
                patch.object(module, "_snapshot") as snapshot,
            ):
                owner = DeferredStorageSession(Mock())
                for restricted in (False, True):
                    owner._source_only, owner._entered = restricted, True
                    with self.assertRaises(TransactionScopeError):
                        module.read_source_current(owner, operation_id=str(uuid4()))
                snapshot.assert_not_called()

    def test_fixed_source_owner_never_exposes_callback_or_refresh_interface(self):
        session = Mock()
        owner = DeferredStorageSession(session)
        owner.restrict_to_oauth_source_reads()
        with self.assertRaises(TransactionScopeError), owner.observation_phase(Mock(), Mock()):
            self.fail("Fixed source owner exposed its session")
        with self.assertRaises(TransactionScopeError):
            owner.restrict_to_oauth_refresh()
        request = ReadRefreshCurrent(f"conn_{uuid4().hex}", OAUTH_AUTHORIZATION_PROFILE_ID)
        with self.assertRaises(TransactionScopeError):
            owner.read_oauth_refresh_current(request)
        session.observation_phase.assert_not_called()
        session.oauth_refresh_reader.assert_not_called()

    def test_used_or_refresh_owner_cannot_be_relabelled_as_a_private_source_reader(self):
        session = Mock()
        session.observation_phase.return_value = nullcontext((object(), "facts"))
        owner = DeferredStorageSession(session)
        with owner.observation_phase(Mock(), Mock()):
            pass
        with self.assertRaises(TransactionScopeError):
            owner.restrict_to_oauth_source_reads()
        owner = DeferredStorageSession(session)
        owner.restrict_to_oauth_refresh()
        with self.assertRaises(TransactionScopeError):
            owner.restrict_to_oauth_source_reads()

    def test_wrong_thread_closed_or_generic_source_read_cannot_touch_transport(self):
        session = Mock()
        owner = DeferredStorageSession(session)
        selectors = dict(operation_id=str(uuid4()), plugin_ids=(), runtime_cursor=None)
        with self.assertRaises(TransactionScopeError):
            owner.read_oauth_source_current(**selectors)
        owner.restrict_to_oauth_source_reads()
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(TransactionScopeError),
        ):
            executor.submit(owner.read_oauth_source_current, **selectors).result()
        owner.close()
        with self.assertRaises(TransactionScopeError):
            owner.read_oauth_source_current(**selectors)
        session._require_read_participants.assert_not_called()
        session.oauth_source_reader.assert_not_called()


class LogicalRefreshOwnerTests(unittest.TestCase):
    def test_published_initial_history_pins_same_native_owner_without_adoption_or_transport(self):
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        native = Mock()
        provider = SQLiteConversationStorageProvider(
            Path("unopened.sqlite3"),
            expected_identity=identity,
            connection_owner=native,
        )
        selected = pinned_provider(provider, history)
        self.assertIs(selected.connection_owner, native)
        self.assertEqual(selected.expected_history, history)
        self.assertIsNone(provider.expected_history)
        self.assertIs(pinned_provider(selected, history), selected)
        foreign = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "b" * 64)
        with self.assertRaises(CoreStorageUnavailable):
            pinned_provider(selected, CoreHistoryAdmission(foreign, foreign.history_id))
        with self.assertRaises(CoreStorageUnavailable):
            pinned_provider(provider, object())
        self.assertEqual(native.mock_calls, [])

    def setUp(self):
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)

    def owner(self, *, history=None, exit_error=None):
        opened, active = [], []

        @contextmanager
        def native_phase():
            session = SimpleNamespace(
                _expected_revision=None, _expected_history=history or self.history
            )
            reader = RefreshPhaseReader(session, components(dialect="sqlite"))
            session.oauth_refresh_reader = lambda: reader
            native = DeferredStorageSession(session)
            native.restrict_to_oauth_refresh()
            opened.append(native)
            active.append(native)
            try:
                yield native
                if exit_error is not None:
                    raise exit_error
            finally:
                native.close()
                active.remove(native)

        owner = LogicalRefreshSession(native_phase)
        self.addCleanup(owner.close)
        return owner, opened, active

    def test_each_command_reacquires_and_releases_native_owner_before_return(self):
        owner, opened, active = self.owner()
        selections = []

        def acquire(native, request):
            self.assertEqual(active, [native])
            reader = native._oauth_refresh_reader
            selections.append(reader._coordinate)
            reader._coordinate = ("connection", "profile")
            return len(opened)

        with patch.object(DeferredStorageSession, "read_oauth_refresh_current", acquire):
            self.assertEqual(owner.read_oauth_refresh_current(object()), 1)
            self.assertEqual(active, [])
            self.assertEqual(owner.read_oauth_refresh_current(object()), 2)
            self.assertEqual(active, [])
        self.assertIsNot(opened[0], opened[1])
        self.assertTrue(all(native._closed for native in opened))
        self.assertEqual(selections, [None, ("connection", "profile")])
        self.assertFalse(hasattr(owner, "_session"))
        self.assertFalse(hasattr(owner, "observation_phase"))

    def test_closed_wrong_thread_and_reentrant_calls_do_not_open_another_phase(self):
        owner, opened, active = self.owner()

        def reenter(native, request):
            with self.assertRaises(TransactionScopeError):
                owner.read_oauth_refresh_current(request)
            self.assertEqual(len(opened), 1)
            return "current"

        with patch.object(DeferredStorageSession, "read_oauth_refresh_current", reenter):
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                self.assertRaises(TransactionScopeError),
            ):
                executor.submit(owner.read_oauth_refresh_current, object()).result()
            self.assertEqual(opened, [])
            self.assertEqual(owner.read_oauth_refresh_current(object()), "current")
            self.assertEqual(active, [])
            owner.close()
            with self.assertRaises(TransactionScopeError):
                owner.read_oauth_refresh_current(object())
            self.assertEqual(len(opened), 1)

    def test_cleanup_failure_withholds_result_and_selectors_without_retry(self):
        failure = TransactionRollbackOutcomeUnknownError("synthetic cleanup loss")
        owner, opened, active = self.owner(exit_error=failure)
        with (
            patch.object(
                DeferredStorageSession, "read_oauth_refresh_current", return_value=object()
            ) as read,
            self.assertRaises(TransactionRollbackOutcomeUnknownError) as raised,
        ):
            owner.read_oauth_refresh_current(object())
            self.fail("Native cleanup failure released a result")
        self.assertIs(raised.exception, failure)
        self.assertEqual(len(opened), 1)
        read.assert_called_once()
        self.assertEqual(active, [])
        self.assertIsNone(owner._selectors)
        failure = RuntimeError("synthetic command failure")
        owner, opened, active = self.owner()
        with (
            patch.object(DeferredStorageSession, "read_oauth_refresh_current", side_effect=failure),
            self.assertRaises(RuntimeError) as raised,
        ):
            owner.read_oauth_refresh_current(object())
        self.assertIs(raised.exception, failure)
        self.assertEqual(len(opened), 1)
        self.assertEqual(active, [])

    def test_shared_selectors_reject_changed_history_before_the_next_query(self):
        source, _, _ = self.owner()
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "b" * 64)
        changed = CoreHistoryAdmission(identity, identity.history_id)
        target, opened, active = self.owner(history=changed)
        with patch.object(DeferredStorageSession, "read_oauth_refresh_current") as read:
            source.read_oauth_refresh_current(object())
            read.reset_mock()
            target.share_oauth_refresh_selectors(source)
            self.assertEqual(opened, [])
            with self.assertRaises(TransactionScopeError):
                target.read_oauth_refresh_current(object())
            read.assert_not_called()
        self.assertEqual(len(opened), 1)
        self.assertEqual(active, [])
        self.assertTrue(opened[0]._closed)

    def test_false_cleanup_receipt_withholds_reads_and_writes_and_retires_owner(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        for writer, expected in (
            (False, AuthorizationCeremonyUnavailable),
            (True, TransactionOutcomeUnknownError),
        ):
            owner, opened, active = self.owner()
            factory = owner._factory

            @contextmanager
            def unconfirmed(factory=factory):
                with factory() as native:
                    session = native._session
                    yield native
                session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            owner._factory = unconfirmed
            method = "execute_oauth_refresh_transition" if writer else "read_oauth_refresh_current"
            values = {"environment": None, "confirm": None} if writer else {}
            with (
                self.subTest(writer=writer),
                patch.object(
                    DeferredStorageSession,
                    method,
                    return_value=object(),
                ) as operation,
                self.assertRaises(expected),
            ):
                getattr(owner, method)(object(), **values)
            self.assertEqual(active, [])
            self.assertEqual(len(opened), 1)
            operation.assert_called_once()
            self.assertIsNone(owner._selectors)
            self.assertTrue(owner._closed)
            with self.assertRaises(TransactionScopeError):
                owner.read_oauth_refresh_current(object())


class OracleClosedConfirmationTests(unittest.TestCase):
    reader_type = OracleProfilePreparationChangeReader
    dialect = "oracle"

    @property
    def _borrow_name(self):
        return "_borrow" if self.dialect == "oracle" else "_open"

    def setUp(self):
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)
        self.owner = self.reader_type(None, self.identity.store_id, expected_history=self.history)
        self.addCleanup(self.owner.close)

    def test_current_observation_requires_cleanup_receipt_after_native_exit(self):
        from importlib import import_module

        module = import_module(
            f"branespace.data_layer.{self.dialect}.extensions.preparation_changes"
        )
        target, name = (
            (self.owner._connections, "borrow")
            if self.dialect == "sqlserver"
            else (module, "runtime_session")
            if self.dialect == "mysql"
            else (module, "open_connection")
        )
        for confirmed in (False, True):

            @contextmanager
            def transport(*args, cleanup_receipt, confirmed=confirmed, **kwargs):
                self.assertTrue(kwargs["confirmation"])
                self.assertIsNotNone(cleanup_receipt)
                yield (object(), object()) if self.dialect == "mysql" else object()
                cleanup_receipt.confirmed = confirmed

            with patch.object(target, name, transport):
                acquire = getattr(self.owner, self._borrow_name)
                if confirmed:
                    with acquire(require_cleanup=True):
                        pass
                else:
                    with (
                        self.assertRaises(ProfilePreparationChangesUnavailable),
                        acquire(require_cleanup=True),
                    ):
                        pass
            self.assertIsNone(self.owner._connection)

    def test_current_admission_restriction_denies_callbacks_and_other_reader_modes(self):
        self.owner.restrict_to_current_admission()
        callback = Mock(side_effect=AssertionError("arbitrary callback executed"))
        with patch.object(self.owner, self._borrow_name) as opened:
            for read in (self.owner.read, lambda: self.owner.observe_phase(callback)):
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    read()
            with self.assertRaises(ValueError):
                self.owner.restrict_to_oauth_confirmation()
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                self.owner.observe_oauth_confirmation(callback)
        callback.assert_not_called()
        opened.assert_not_called()

    def test_used_or_oauth_reader_cannot_become_a_closed_admission_reader(self):
        for mode in ("used", "open", "oauth", "closed"):
            with self.subTest(mode=mode):
                reader = self.reader_type(
                    None, self.identity.store_id, expected_history=self.history
                )
                reader._used = mode == "used"
                reader._connection = object() if mode == "open" else None
                reader._oauth_confirmation_only = mode == "oauth"
                reader._closed = mode == "closed"
                with self.assertRaises(ValueError):
                    reader.restrict_to_current_admission()

    def test_closed_admission_reads_fresh_facts_and_releases_only_after_cleanup(self):
        from importlib import import_module

        from branespace.data_layer.transactions.admission import CurrentStorageObservation
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        fixed = import_module(f"branespace.data_layer.{self.dialect}.transactions.fixed_reads")
        history = import_module(f"branespace.data_layer.{self.dialect}.runtime.history")
        self.owner.restrict_to_current_admission()
        result = CurrentStorageObservation(
            self.history,
            None,
            ProfilePreparationChangeCursor(
                self.identity.store_id, self.history.history_id, 0, None, None, None
            ),
        )
        closed = []

        @contextmanager
        def snapshot(_transactions):
            yield

        @contextmanager
        def borrowed(**options):
            self.assertIsNone(self.owner._connection)
            self.owner._connection = SimpleNamespace(autocommit=True)
            try:
                yield object()
            finally:
                self.owner._connection = None
                closed.append(True)

        with (
            patch.object(self.owner, self._borrow_name, borrowed),
            patch.object(fixed, "_snapshot", snapshot),
            patch.object(history, "_read_current_admission", return_value=result) as query,
        ):
            for index in range(2):
                self.assertIs(self.owner.observe_current(cursor=result.cursor), result)
                self.assertEqual(len(closed), index + 1)
            self.assertEqual(query.call_count, 2, "A previous observation was reused")

    def test_closed_admission_failure_discards_transport_without_retry_or_result(self):
        from importlib import import_module

        from branespace.data_layer.transactions.admission import CurrentStorageObservation
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        fixed = import_module(f"branespace.data_layer.{self.dialect}.transactions.fixed_reads")
        history = import_module(f"branespace.data_layer.{self.dialect}.runtime.history")
        self.owner.restrict_to_current_admission()
        cursor = ProfilePreparationChangeCursor(
            self.identity.store_id, self.history.history_id, 0, None, None, None
        )
        result = CurrentStorageObservation(self.history, None, cursor)

        @contextmanager
        def failed_cleanup(_transactions):
            yield
            raise TransactionRollbackOutcomeUnknownError("synthetic cleanup loss")

        for value, snapshot in ((object(), nullcontext), (result, failed_cleanup)):
            failures, released = [], []

            @contextmanager
            def borrowed(*, failures=failures, released=released, **options):
                self.assertIsNone(self.owner._connection)
                self.owner._connection = SimpleNamespace(autocommit=True)
                try:
                    yield object()
                except BaseException:
                    failures.append(True)
                    raise
                finally:
                    self.owner._connection = None
                    released.append(True)

            with (
                self.subTest(cleanup=snapshot.__name__),
                patch.object(self.owner, self._borrow_name, borrowed),
                patch.object(fixed, "_snapshot", snapshot),
                patch.object(history, "_read_current_admission", return_value=value) as query,
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                self.owner.observe_current(cursor=cursor)
            query.assert_called_once()
            self.assertEqual(failures, [True])
            self.assertEqual(released, [True])
            self.assertIsNone(self.owner._connection)

    def test_restriction_denies_all_generic_callbacks_before_opening_transport(self):
        self.owner.restrict_to_oauth_confirmation()
        callback = Mock(side_effect=AssertionError("arbitrary callback executed"))
        with (
            patch.object(self.owner, self._borrow_name) as opened,
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            self.owner.observe_phase(callback)
        callback.assert_not_called()
        opened.assert_not_called()

    def test_even_a_failed_generic_read_prevents_later_restriction(self):
        with (
            patch.object(
                self.owner, self._borrow_name, side_effect=RuntimeError("synthetic open failure")
            ),
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            self.owner.read()
        with self.assertRaises(ValueError):
            self.owner.restrict_to_oauth_confirmation()

    def test_unissued_confirmation_is_rejected_before_opening_transport(self):
        session = SimpleNamespace(_expected_revision=None, _expected_history=self.history)
        reader = RefreshPhaseReader(session, components(dialect=self.dialect))
        request = RefreshPhaseConfirmation(reader, {}, None)
        self.owner.restrict_to_oauth_confirmation()
        with (
            patch.object(self.owner, self._borrow_name) as opened,
            self.assertRaises(ProfilePreparationChangesUnavailable),
        ):
            self.owner.observe_oauth_confirmation(request)
        opened.assert_not_called()

    def test_confirmation_does_not_retain_a_mutable_reader(self):
        session = SimpleNamespace(_expected_revision=None, _expected_history=self.history)
        reader = RefreshPhaseReader(session, components(dialect=self.dialect))
        request = RefreshPhaseConfirmation(reader, {}, None)
        self.assertFalse(hasattr(request, "reader"))
        with self.assertRaises(AttributeError):
            reader._full = Mock()
        self.assertFalse(hasattr(reader, "__dict__"))
        with self.assertRaises(TypeError):
            request.options["live"] = True

    def test_source_confirmation_cannot_be_forged_or_replaced_with_a_callback(self):
        from branespace.data_layer.authorization_journal.phase.source_confirmation import (
            SourcePhaseConfirmation,
        )
        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseReader,
        )
        from branespace.data_layer.authorization_journal.source.inputs import InputRoots
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )

        session = SimpleNamespace(_expected_revision=None, _expected_history=self.history)
        reader = SourcePhaseReader(session, components(dialect=self.dialect))
        cursor = ProfilePreparationChangeCursor(
            self.identity.store_id, self.history.history_id, 0, None, None, None
        )
        request = SourcePhaseConfirmation(
            reader, InputRoots(f"conn_{uuid4().hex}", str(uuid4()), str(uuid4())), (), cursor
        )
        self.owner.restrict_to_oauth_confirmation()
        callback = Mock(side_effect=AssertionError("Unissued acquisition executed"))
        for value in (request, callback):
            with (
                patch.object(self.owner, self._borrow_name) as opened,
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                self.owner.observe_oauth_confirmation(value)
            opened.assert_not_called()
        callback.assert_not_called()
        self.assertFalse(hasattr(request, "reader"))
        with self.assertRaises(AttributeError):
            reader._read = callback
