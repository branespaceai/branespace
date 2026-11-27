"""Actual SQLite callback lifetime, custody and detached completion evidence."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)


class RunStorageTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "core.sqlite3"
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        SQLiteCoreStorageBootstrap(path).initialize(identity)
        self.history = CoreHistoryAdmission(identity, identity.history_id)
        self.native = SQLiteConnectionOwner(path)
        self.addCleanup(self.native.close)
        self.provider = SQLiteConversationStorageProvider(
            path, expected_identity=identity, connection_owner=self.native
        )
        self.storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.storage.close)

    def test_construction_and_unused_close_do_not_open_physical_resources(self):
        self.assertEqual(self.native.state().owned, 0)
        self.storage.close()
        self.storage.close()
        self.assertEqual(self.native.state().owned, 0)
        with self.assertRaises(TransactionScopeError), self.storage.read("closed"):
            self.fail("closed logical owner admitted a callback")
        # Logical close does not close the independently owned selected provider.
        with self.provider.session(readonly=True):
            self.assertEqual(self.native.state().active, 1)

    def test_each_phase_retires_repositories_and_captured_methods_before_dispatch(self):
        with self.storage.read("first") as first:
            session = first.session
            retained = session.events.get_event
            connection = session._connection.native_for_validation()
            self.assertEqual(self.native.state().active, 1)
        self.assertEqual(self.native.state().active, 0)
        with self.assertRaises(TransactionScopeError):
            _ = first.session
        with self.storage.read("second") as second:
            self.assertIsNot(first, second)
            self.assertIsNot(session, second.session)
            self.assertIs(second.session._connection.native_for_validation(), connection)
            with self.assertRaises(TransactionScopeError):
                retained(str(uuid4()))
        self.assertEqual(self.native.state().active, 0)

    def test_read_callback_gate_precedes_checkout_and_outlives_native_cleanup(self):
        from branespace.app.services.agents.runs.function_tools.execution import persistence

        gate = persistence.plugin_runtime_callback_gate
        attempted, checkout = Event(), Event()
        order = []
        original_session = self.provider.phase_session

        @contextmanager
        def observed_gate():
            attempted.set()
            with gate():
                order.append("gate.enter")
                try:
                    yield
                finally:
                    order.append("gate.exit")

        @contextmanager
        def observed_session(_provider, **kwargs):
            self.assertEqual(order[-1], "gate.enter")
            checkout.set()
            with original_session(**kwargs) as session:
                order.append("session.enter")
                yield session
            self.assertEqual(self.native.state().active, 0)
            order.append("session.exit")

        def read():
            logical = RunStorage(self.provider, self.history)
            try:
                # Same-thread callbacks can re-enter the real gate.
                with logical.read("gate.order"), gate():
                    self.assertEqual(self.native.state().active, 1)
                    order.append("callback")
            finally:
                logical.close()

        with (
            patch.object(persistence, "plugin_runtime_callback_gate", observed_gate),
            patch.object(type(self.provider), "phase_session", observed_session),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            with gate():
                pending = executor.submit(read)
                self.assertTrue(attempted.wait(timeout=2))
                self.assertFalse(checkout.wait(timeout=0.05))
                self.assertEqual(self.native.state().owned, 0)
            pending.result(timeout=2)
        self.assertEqual(
            order, ["gate.enter", "session.enter", "callback", "session.exit", "gate.exit"]
        )
        self.assertEqual(self.native.state().active, 0)

    def test_phase_checks_do_not_repeat_native_history_reads(self):
        with self.storage.read("coherent") as phase:
            history = phase.session.history
            with patch.object(
                type(history), "require_current", wraps=history.require_current
            ) as check:
                for _ in range(20):
                    self.storage.require_phase(phase, scope=None)
                    phase.require()
                    self.assertIs(phase.session, phase.session)
                self.assertEqual(check.call_count, 0)

    def test_stable_reads_belong_to_the_live_selected_snapshot_or_excluded_writer(self):
        with self.storage.read("snapshot") as snapshot:
            self.assertTrue(snapshot.supports_stable_reads())
        with self.assertRaises(TransactionScopeError):
            snapshot.supports_stable_reads()

        with (
            self.provider.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.assertTrue(owner.supports_stable_reads(session, scope))
            self.assertFalse(owner.supports_stable_reads(session, None))
            self.assertFalse(owner.supports_stable_reads(object(), scope))
            with patch(
                "branespace.data_layer.common.transactions.observations.fixed_writer_reads_excluded",
                return_value=False,
            ):
                self.assertFalse(owner.supports_stable_reads(session, scope))
        self.assertFalse(owner.supports_stable_reads(session, scope))

    def test_other_phase_owners_keep_plain_admission_and_independent_reads(self):
        open_phase = self.provider.phase_session

        @contextmanager
        def supplied_phase(_provider, **options):
            with open_phase(**options) as owner:
                yield SimpleNamespace(
                    admitted_read=owner.admitted_read,
                    admitted_transaction=owner.admitted_transaction,
                    admitted_readback_transaction=lambda: owner.admitted_readback_transaction(),
                    select_tool_readback=lambda **_: self.fail(
                        "Supplied owner received receipt selectors"
                    ),
                    supports_stable_reads=lambda *_: self.fail(
                        "Supplied owner claimed stable reads"
                    ),
                )

        selectors = dict(invocation_id=str(uuid4()), grants=(), catalog=None)
        with patch.object(type(self.provider), "phase_session", supplied_phase):
            with self.storage.read("snapshot") as snapshot:
                self.assertFalse(snapshot.supports_stable_reads())
            with self.storage.write("receipt", tool_inputs=selectors) as writer:
                self.assertFalse(writer.supports_stable_reads())
            with self.storage._tool_revalidation_readback(**selectors) as readback:
                self.assertFalse(readback.supports_stable_reads())

    def test_one_read_observation_retires_phase_without_independent_confirmation(self):
        from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
            SQLiteProfilePreparationChangeReader,
        )

        entered = []
        failure = AssertionError("Ordinary read opened an independent confirmation")
        with (
            patch.object(
                SQLiteProfilePreparationChangeReader, "observe_current", side_effect=failure
            ),
            self.storage.read("one.observation") as phase,
        ):
            entered.append(True)
            retained = phase.session.events.get_event
            phase.require()
        self.assertEqual(entered, [True])
        self.assertEqual(self.native.state().active, 0)
        with self.assertRaises(TransactionScopeError):
            phase.require()
        with self.assertRaises(TransactionScopeError):
            retained(str(uuid4()))
        with self.storage.read("after.failure") as fresh:
            fresh.require()

    def test_foreign_participant_is_rejected_at_use_before_exit_validation(self):
        with (
            self.storage.read("main") as phase,
            self.provider.session(readonly=True) as foreign,
            foreign.read_snapshot(),
        ):
            with (
                patch.object(phase.session, "events", foreign.events),
                self.assertRaises(TransactionScopeError),
            ):
                self.storage.require_phase(phase)
            self.storage.require_phase(phase)
        self.assertEqual(self.native.state().active, 0)

    def test_model_start_writer_requires_cleanup_proof_without_erasing_commit(self):
        original = type(self.provider).phase_session
        for receipt in (None, SimpleNamespace(confirmed=False)):
            with self.subTest(missing=receipt is None):

                @contextmanager
                def unconfirmed(provider, _receipt=receipt, **options):
                    with original(provider, **options) as native:
                        yield native
                    native._session._fact_cleanup_receipt = _receipt

                with (
                    patch.object(type(self.provider), "phase_session", unconfirmed),
                    self.assertRaises(TransactionCommittedCleanupError),
                    self.storage.model_start_writer() as phase,
                ):
                    phase.require()
                self.assertEqual(self.native.state().active, 0)
                with self.assertRaises(TransactionOutcomeUnknownError):
                    phase.require_rolled_back()

    def test_foreign_history_fails_before_yield_and_releases_checkout(self):
        changed = replace(self.history.identity, store_id=str(uuid4()))
        foreign = RunStorage(self.provider, replace(self.history, identity=changed))
        self.addCleanup(foreign.close)
        with self.assertRaises(CoreStorageUnavailable), foreign.read("foreign"):
            self.fail("foreign history yielded a usable phase")
        self.assertEqual(self.native.state().active, 0)

    def test_nested_foreign_and_cross_thread_phases_are_rejected_before_checkout(self):
        other = RunStorage(self.provider, self.history)
        self.addCleanup(other.close)
        with self.storage.write("writer") as phase:
            with self.assertRaises(TransactionScopeError), self.storage.read("nested"):
                self.fail("nested callback admitted")
            with self.assertRaises(TransactionScopeError):
                other.require_phase(phase)
            with self.assertRaises(TransactionScopeError):
                phase.require(scope=object())
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                self.assertRaises(TransactionScopeError),
            ):
                executor.submit(phase.require).result(timeout=2)
            self.assertEqual(self.native.state().active, 1)
        with self.assertRaises(TransactionScopeError):
            phase.require()

    def test_confirmed_rollback_has_detached_proof_without_native_access(self):
        failure = LookupError("callback failed")
        with self.assertRaises(LookupError) as caught, self.storage.write("failed") as phase:
            raise failure
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.native.state().active, 0)
        phase.require_rolled_back()
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(TransactionScopeError),
        ):
            executor.submit(phase.require_rolled_back).result(timeout=2)
        with self.storage.write("successful") as success:
            pass
        with self.assertRaises(TransactionOutcomeUnknownError):
            success.require_rolled_back()

    def test_unconfirmed_outcome_is_preserved_and_never_implies_rollback(self):
        original_session = self.provider.phase_session
        unknown = TransactionCommitOutcomeUnknownError("injected lost acknowledgement")

        @contextmanager
        def session(_provider, *args, **kwargs):
            with original_session(*args, **kwargs) as owner:
                original_transaction = owner.admitted_transaction

                @contextmanager
                def uncertain_transaction(_owner, **options):
                    with original_transaction(**options) as result:
                        yield result
                    raise unknown

                with patch.object(type(owner), "admitted_transaction", uncertain_transaction):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", session),
            self.assertRaises(TransactionCommitOutcomeUnknownError) as caught,
            self.storage.write("uncertain") as phase,
        ):
            pass
        self.assertIs(caught.exception, unknown)
        self.assertEqual(self.native.state().active, 0)
        with self.assertRaises(TransactionOutcomeUnknownError):
            phase.require_rolled_back()

    def test_active_close_fences_new_callbacks_and_does_not_hide_active_native_resource(self):
        with self.assertRaises(TransactionScopeError), self.storage.read("active"):
            with self.assertRaises(TransactionScopeError):
                self.storage.close()
            self.assertEqual(self.native.state().active, 1)
        self.assertEqual(self.native.state().active, 0)
        self.storage.close()
