"""Helper custody is local; native admission and callback guards stay at boundaries."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import test_history
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ParticipantLifetimeContract:
    def oauth_tool(self):
        """Synthetic canonical dispatch; no credential or provider call is admitted."""
        from tests.contract.tools.agent.test_binding_authority import DIGEST
        from tests.integration.agents.function_tools.storage.test_journal import (
            SelectedJournalFixture,
        )
        from tests.integration.extensions.authorization.registration_storage.test_resource_custody import (
            ResourceCustodyContract,
        )

        provider = self.provider()
        fixture = SimpleNamespace(
            provider=provider,
            reopen=lambda: provider,
            assertEqual=self.assertEqual,
            addCleanup=self.addCleanup,
        )
        SelectedJournalFixture.arrange_runtime(fixture)
        with provider.session() as session:
            current = ResourceCustodyContract._tool_record(fixture, DIGEST, session)
        return fixture.run_storage, current

    def test_oauth_rejection_and_custody_closure_are_registered_phase_writes(self):
        storage, current = self.oauth_tool()
        identity = current.reservation.payload["invocation_id"]
        with storage.write("fixture.oauth.reject") as phase:
            rejection = phase.session.tool_invocations.invalidate_oauth_recipient(
                scope=phase.scope,
                expected=current,
                require_evidence=lambda observed: self.assertEqual(observed, current),
            )
        with storage.write("fixture.oauth.close") as phase:
            closure = phase.session.tool_invocations.close_credential_custody(
                scope=phase.scope,
                expected=current,
                closure_method="owner_reconciled",
                require_evidence=lambda observed: self.assertEqual(observed, current),
            )
        with storage.read("fixture.oauth.receipts") as phase:
            tools = phase.session.tool_invocations
            self.assertEqual(tools.inspect_oauth_recipient_rejection(identity), rejection)
            self.assertEqual(tools.inspect_credential_custody_closure(identity), closure)
            self.assertEqual(tools.get(identity), current)
            self.assertIsNone(current.settlement)

    def test_oauth_receipt_proof_cannot_acknowledge_an_unrelated_callback_write(self):
        storage, current = self.oauth_tool()
        with storage.read("fixture.oauth.before") as phase:
            before = phase.session.events.head_sequence()
        for method, arguments in (
            ("invalidate_oauth_recipient", {}),
            ("close_credential_custody", {"closure_method": "owner_reconciled"}),
        ):
            with self.subTest(command=method):
                with (
                    self.assertRaises(TransactionScopeError),
                    storage.write("fixture.oauth.bad_proof") as phase,
                ):

                    def mutate(observed):
                        self.assertEqual(observed, current)
                        self.append(phase)

                    getattr(phase.session.tool_invocations, method)(
                        scope=phase.scope,
                        expected=current,
                        require_evidence=mutate,
                        **arguments,
                    )
                with storage.read("fixture.oauth.after") as phase:
                    self.assertEqual(phase.session.events.head_sequence(), before)
                    self.assertEqual(
                        phase.session.tool_invocations.get(
                            current.reservation.payload["invocation_id"]
                        ),
                        current,
                    )

    def test_admitted_read_owns_one_snapshot_and_next_read_sees_committed_changes(self):
        from branespace.data_layer.transactions.fact_readers import read_committed_revision

        storage = self.run_storage()
        with (
            storage.provider.session() as writer,
            storage.provider.phase_session(
                readonly=True, expected_history=storage.history
            ) as owner,
        ):
            if self.dialect == "sqlite":
                self.connection.execute("PRAGMA journal_mode=WAL")
            owner._confirmation_factory = lambda: self.fail("second admission acquisition")
            with owner.admitted_read() as (session, history):
                self.assertEqual(history, storage.history)
                phase = session.transactions._storage_phase
                head = session.events.head_sequence()
                counter = read_committed_revision(session, dialect=self.dialect)
                self.assertIsNotNone(counter)
                with writer.transaction():
                    event = self.append(SimpleNamespace(session=writer))
                self.assertGreater(event.sequence, head)
                checkpoint = phase.checkpoint(None)
                phase.require_unchanged(None, checkpoint)
                self.assertEqual(read_committed_revision(session, dialect=self.dialect), counter)
                self.assertEqual(session.events.head_sequence(), head)
                self.assertIsNone(session.events.get_event(event.id))
            self.assertTrue(phase._closed)
            with self.assertRaises(TransactionScopeError):
                phase.require_scope(None)
            with owner.admitted_read() as (session, _):
                self.assertEqual(session.events.get_event(event.id), event)
                self.assertNotEqual(read_committed_revision(session, dialect=self.dialect), counter)
            self.assertIsNone(owner._current_confirmation)

    def test_warm_readonly_counter_rejects_replaced_transaction_owner(self):
        from branespace.data_layer.transactions.fact_readers import read_committed_revision

        storage = self.run_storage()
        with (
            storage.read("participant.clock_owner") as entered,
            storage.provider.session(readonly=True) as foreign,
        ):
            session = entered.session
            self.assertIsNotNone(read_committed_revision(session, dialect=self.dialect))
            original = session.transactions
            foreign_phase = foreign.transactions._storage_phase
            reached = []
            try:
                # A real second manager cannot borrow the first manager's warm
                # phase even when the phase handle is copied alongside it.
                foreign.transactions._storage_phase = original._storage_phase
                session.transactions = foreign.transactions
                with self.assertRaises(TransactionScopeError):
                    read_committed_revision(session, dialect=self.dialect)
                    reached.append(True)
            finally:
                session.transactions = original
                foreign.transactions._storage_phase = foreign_phase
            self.assertEqual(reached, [])

    def test_explicit_read_completion_observes_changes_after_snapshot_cleanup(self):
        storage = self.run_storage()
        with (
            storage.provider.session() as writer,
            storage.provider.phase_session(
                readonly=True, expected_history=storage.history
            ) as owner,
        ):
            if self.dialect == "sqlite":
                self.connection.execute("PRAGMA journal_mode=WAL")
            for changed in (False, True):
                with self.subTest(changed=changed):
                    with owner.admitted_read_with_completion() as (session, _, completion):
                        self.assertFalse(completion.unchanged())
                        phase = session.transactions._storage_phase
                        if changed:
                            with writer.transaction():
                                event = self.append(SimpleNamespace(session=writer))
                            self.assertIsNone(session.events.get_event(event.id))
                    self.assertTrue(phase._closed)
                    self.assertEqual(completion.unchanged(), not changed)
            self.assertIsNotNone(owner._current_confirmation)
        self.assertIsNone(owner._current_confirmation)

    def test_admitted_read_rejects_changed_pins_before_entry_and_release(self):
        storage = self.run_storage()
        for before_entry in (True, False):
            with (
                self.subTest(before_entry=before_entry),
                storage.provider.phase_session(
                    readonly=True, expected_history=storage.history
                ) as owner,
            ):
                released = []
                with self.assertRaises(CoreStorageUnavailable):
                    if before_entry:
                        owner._session._expected_history = None
                    with owner.admitted_read() as (session, _):
                        phase = session.transactions._storage_phase
                        session._expected_history = None
                    released.append(True)
                self.assertEqual(released, [])
                if not before_entry:
                    self.assertTrue(phase._closed)

    def test_live_phase_rejects_changed_admission_locally_before_reusing_facts(self):
        storage = self.run_storage()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        for acquire in (storage.read, storage.write):
            with acquire("participant.pins") as phase:
                phase.require()
                for name in ("_expected_history", "_expected_revision", "_expected_identity"):
                    with self.subTest(operation=acquire.__name__, pin=name):
                        with (
                            patch.object(phase.session, name, object(), create=True),
                            meter.enabled(),
                            meter.measure("changed_pin"),
                        ):
                            with self.assertRaises(TransactionScopeError):
                                phase.require()
                            with self.assertRaises(TransactionScopeError):
                                phase.session.require_participants(phase.scope)
                        phase.require()
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["calls"], [])

    def test_fixed_fact_nested_validators_share_local_custody_without_sql(self):
        from branespace.data_layer.transactions.observations import fixed_currentness_acquisition

        storage = self.run_storage()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with fixed_currentness_acquisition(
            storage.provider, history=storage.history, dialect=self.dialect
        ) as (session, _, _):
            phase = session.transactions._storage_phase
            with meter.enabled(), meter.measure("nested_validation"):
                for _ in range(20):
                    checkpoint = phase.checkpoint(None)
                    session.require_coherent_read()
                    phase.require_unchanged(None, checkpoint)
            self.assertTrue(meter.report()["valid"])
            self.assertEqual(meter.report()["calls"], [])

    def test_fixed_fact_acquisition_has_one_owner_and_no_independent_confirmation(self):
        from branespace.data_layer.transactions.observations import fixed_currentness_acquisition

        storage = self.run_storage()
        provider = storage.provider
        from branespace.data_layer.transactions import fact_readers

        open_phase = fact_readers.closed_read_phase
        owners = []

        @contextmanager
        def observed(selected, **options):
            with open_phase(selected, **options) as owner:
                owners.append(owner)
                owner._confirmation_factory = lambda: self.fail("second read owner")
                yield owner

        with (
            patch.object(fact_readers, "closed_read_phase", observed),
            fixed_currentness_acquisition(
                provider, history=storage.history, dialect=self.dialect
            ) as (session, history, _clock),
        ):
            self.assertEqual(history, storage.history)
            self.assertGreater(session.events.head_sequence(), 0)
            phase = session.transactions._storage_phase
            self.assertIsNone(phase.scope)
            self.assertEqual(phase.observation.history, history)
        self.assertEqual(len(owners), 1)
        self.assertTrue(phase._closed)
        self.assertFalse(owners[0]._entered)

    def test_retained_miss_uses_one_borrower_and_one_coherent_payload_snapshot(self):
        from branespace.data_layer.transactions import fact_readers
        from branespace.data_layer.transactions.observations import retained_currentness_acquisition
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        storage = self.run_storage()
        provider = storage.provider
        if provider.expected_revision is None:
            provider = replace(
                provider,
                expected_revision=CoreStorageRevision(
                    storage.history.identity,
                    1,
                    "c" * 64,
                    storage.history.identity.bootstrap_digest,
                ),
            )
        if self.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            resources = MySQLRuntimeConnections(
                self.runtime, expected_revision=provider.expected_revision
            )
            self.addCleanup(resources.close)
            provider = replace(provider, resources=resources)
        original, owners, cuts = fact_readers.closed_read_phase, [], []

        @contextmanager
        def observed(selected, **options):
            with original(selected, **options) as owner:
                owners.append(owner)
                if self.dialect == "sqlite":
                    self.connection.execute("PRAGMA journal_mode=WAL")
                yield owner

        def miss(observation, namespace, clock):
            self.assertEqual(observation.history, storage.history)
            self.assertEqual(namespace.history, storage.history)
            self.assertIsNotNone(clock)
            cuts.append(observation.cursor)
            return None

        with (
            provider.session() as writer,
            patch.object(fact_readers, "closed_read_phase", observed),
            retained_currentness_acquisition(
                provider, history=storage.history, dialect=self.dialect, reuse=miss
            ) as (session, history, clock, retained),
        ):
            self.assertIsNone(retained)
            self.assertEqual(history, storage.history)
            self.assertIsNotNone(clock)
            phase = session.transactions._storage_phase
            self.assertEqual(session.events.head_sequence(), cuts[0].sequence)
            # A cache miss and its payload keep the same snapshot on every engine.
            with writer.transaction():
                later = writer.events.append(
                    event_type="fixture.currentness.cut",
                    source="fixture.test",
                    actor_id=None,
                    payload={},
                )
            self.assertEqual(session.events.head_sequence(), cuts[0].sequence)
            self.assertIsNone(session.events.get_event(later.id))
        self.assertEqual(len(owners), 1)
        self.assertEqual(len(cuts), 1)
        self.assertTrue(phase._closed)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(later.id), later)

    def test_fixed_fact_acquisition_rejects_changed_pins_before_release(self):
        from branespace.data_layer.transactions.observations import fixed_currentness_acquisition

        storage = self.run_storage()
        released = []
        with self.assertRaises(TransactionScopeError):
            with fixed_currentness_acquisition(
                storage.provider, history=storage.history, dialect=self.dialect
            ) as (session, _, _):
                phase = session.transactions._storage_phase
                session._expected_history = None
            released.append(True)
        self.assertEqual(released, [])
        self.assertTrue(phase._closed)

    def run_storage(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        storage = RunStorage(provider, history)
        self.addCleanup(storage.close)
        return storage

    def append(self, phase, *, owned=False):
        append = (
            phase.session.events.append_in_current_transaction
            if owned
            else phase.session.events.append
        )
        return append(
            **({"scope": phase.scope} if owned else {}),
            event_type="test.participant.lifetime",
            actor_id=None,
            source="test.participant",
            payload={},
        )

    def test_run_writer_never_opens_a_preliminary_general_session(self):
        storage = self.run_storage()
        with (
            patch.object(
                type(storage.provider), "session", side_effect=AssertionError("preflight")
            ),
            storage.write("writer.one_transaction") as phase,
        ):
            self.assertIs(phase.session.transactions._storage_phase.scope, phase.scope)
            event = self.append(phase, owned=True)
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)

    def test_native_writer_is_the_only_storage_admission_owner(self):
        storage = self.run_storage()
        open_phase = type(storage.provider).phase_session
        boundaries = []

        @contextmanager
        def observed(provider, **options):
            with open_phase(provider, **options) as owner:
                transaction = owner.admitted_transaction

                @contextmanager
                def admission(active):
                    self.assertIs(active, owner)
                    with transaction() as result:
                        boundaries.append(("enter", result[1]))
                        yield result
                    boundaries.append(("exit", result[1]))

                with (
                    patch.object(type(owner), "admitted_transaction", admission),
                    patch.object(
                        type(owner),
                        "transaction",
                        side_effect=AssertionError("duplicate generic acquisition"),
                    ),
                ):
                    yield owner

        with (
            patch.object(type(storage.provider), "phase_session", observed),
            storage.write("writer.one_admission") as phase,
        ):
            self.assertEqual(boundaries, [("enter", phase.scope)])
            event = self.append(phase, owned=True)
            phase.require()
            scope = phase.scope
        self.assertEqual(boundaries, [("enter", scope), ("exit", scope)])
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)

    def test_generic_writer_rejects_rebinding_its_captured_history(self):
        storage = self.run_storage()
        with storage.provider.phase_session(expected_history=storage.history) as owner:
            with self.assertRaises(CoreStorageUnavailable), owner.transaction() as (session, scope):
                event = self.append(SimpleNamespace(session=session))
                # Dropping the pin would otherwise permit admitting an unenrolled
                # store again. The original owner's expectation must not change.
                session._expected_history = None
            session.transactions.require_rolled_back(scope)
            with self.assertRaises(CoreStorageUnavailable), owner.transaction():
                self.fail("later transaction adopted the changed history pin")
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_native_boundary_rejects_a_changed_canonical_history(self):
        storage = self.run_storage()
        with self.assertRaises(CoreStorageUnavailable), storage.write("writer.history") as phase:
            event = phase.session.events.append_in_current_transaction(
                scope=phase.scope,
                event_type=CORE_HISTORY_TRANSITION_EVENT,
                actor_id="local.node.operator",
                source=CORE_STORE_EVENT_SOURCE,
                payload={},
            )
            # Local custody stays valid. The native owner's final admission
            # must observe the invalid canonical transition and abort the write.
            phase.require()
        phase.require_rolled_back()
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_generic_writer_rejects_reentry_and_close_before_commit(self):
        storage = self.run_storage()
        with storage.provider.phase_session(expected_history=storage.history) as owner:
            with self.assertRaises(TransactionScopeError), owner.transaction() as (session, scope):
                event = self.append(SimpleNamespace(session=session))
                for enter in (owner.transaction, owner.admitted_read, owner.admitted_transaction):
                    with self.assertRaises(TransactionScopeError), enter():
                        self.fail("nested native owner was admitted")
                owner.close()
            session.transactions.require_rolled_back(scope)
            with self.assertRaises(TransactionScopeError), owner.transaction():
                self.fail("closed owner was admitted")
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_run_writer_preserves_commit_when_cleanup_is_unconfirmed(self):
        storage = self.run_storage()
        open_phase = type(storage.provider).phase_session

        @contextmanager
        def unconfirmed(provider, **options):
            with open_phase(provider, **options) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(type(storage.provider), "phase_session", unconfirmed),
            self.assertRaises(TransactionCommittedCleanupError),
            storage.write("writer.cleanup") as phase,
        ):
            event = self.append(phase, owned=True)
        with self.assertRaises(TransactionOutcomeUnknownError):
            phase.require_rolled_back()
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)

    def test_helper_custody_after_writes_issues_no_sql(self):
        storage = self.run_storage()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with storage.write("participant.lifetime") as phase:
            event = self.append(phase, owned=True)
            with meter.enabled(), meter.measure("helper_custody"):
                for _ in range(20):
                    phase.require()
                    storage.require_phase(phase, scope=phase.scope)
                    phase.session.require_participant_lifetime(phase.scope)
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["calls"], [])
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)

    def test_session_helpers_share_writer_admission_after_a_write(self):
        provider = self.provider()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with provider.session() as session:
            require = session.require_participants
            with patch.object(session, "require_participants", wraps=require) as boundaries:
                with session.transaction() as scope:
                    event = self.append(SimpleNamespace(session=session))
                    session.require_active(scope)
                    after_write = boundaries.call_count
                    self.assertGreaterEqual(after_write, 1)
                    with meter.enabled(), meter.measure("session_helpers"):
                        for _ in range(20):
                            session.require_active(scope)
                    self.assertEqual(boundaries.call_count, after_write)
                self.assertEqual(boundaries.call_count, after_write + 1)
            self.assertIsNone(session._participant_admission)
        report = meter.report()
        self.assertTrue(report["valid"])
        product = report["windows"].get("session_helpers", {}).get("product", {})
        self.assertEqual(product.get("execute", 0), 0)
        self.assertEqual(product.get("executemany", 0), 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)

    def test_bare_transaction_helpers_retain_full_admission(self):
        provider = self.provider()
        with provider.session() as session:
            with (
                self.assertRaises(CoreStorageUnavailable),
                session.transactions.transaction() as scope,
            ):
                event = session.events.append(
                    event_type=CORE_HISTORY_TRANSITION_EVENT,
                    actor_id="local.node.operator",
                    source=CORE_STORE_EVENT_SOURCE,
                    payload={},
                )
                session.require_active(scope)
                self.fail("bare transaction helper omitted storage admission")
            session.transactions.require_rolled_back(scope)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_admitted_helpers_reject_changed_binding_and_expired_scope(self):
        storage = self.run_storage()
        with storage.provider.phase_session(expected_history=storage.history) as owner:
            with owner.transaction() as (session, scope):
                with self.assertRaises(TransactionScopeError):
                    session.require_active(object())
                with (
                    patch.object(session.events, "_connection", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    session.require_active(scope)
                with (
                    patch.object(session, "_expected_history", None),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    session.require_active(scope)
                with (
                    ThreadPoolExecutor(max_workers=1) as executor,
                    self.assertRaises(TransactionScopeError),
                ):
                    executor.submit(session.require_active, scope).result(timeout=2)
                session.require_active(scope)
            self.assertIsNone(session._participant_admission)
            with self.assertRaises(TransactionScopeError):
                session.require_active(scope)

    def test_local_checks_reject_foreign_participants_scopes_threads_and_retirement(self):
        storage = self.run_storage()
        with storage.write("participant.custody") as phase:
            session, scope = phase.session, phase.scope
            for participant in (session.events, session.transactions):
                with (
                    patch.object(participant, "_connection", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    phase.require()
            with self.assertRaises(TransactionScopeError):
                session.require_participant_lifetime(object())
            with ThreadPoolExecutor(max_workers=1) as executor:
                for check in (phase.require, lambda: session.require_participant_lifetime(scope)):
                    with self.assertRaises(TransactionScopeError):
                        executor.submit(check).result(timeout=2)
            phase.require()
        for check in (phase.require, lambda: session.require_participant_lifetime(scope)):
            with self.assertRaises(TransactionScopeError):
                check()

    def test_live_phase_rejects_rebinding_history_and_rolls_back(self):
        storage = self.run_storage()
        identity = replace(storage.history.identity, history_id=str(uuid4()))
        foreign_history = replace(
            storage.history, identity=identity, history_id=identity.history_id
        )
        reached = []
        with (
            self.assertRaises(TransactionScopeError),
            storage.write("participant.history") as phase,
        ):
            event = self.append(phase, owned=True)
            phase.session._expected_history = foreign_history
            # Comparing the captured owner pin grants no new storage authority.
            phase.require()
            reached.append(True)
        self.assertEqual(reached, [])
        phase.require_rolled_back()
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_callback_mutation_witness_still_rejects_writes_and_rolls_back(self):
        storage = self.run_storage()
        with (
            self.assertRaises(TransactionScopeError),
            storage.write("participant.callback") as phase,
        ):
            transactions = phase.session.transactions
            checkpoint = transactions.phase_checkpoint(phase.scope)
            event = self.append(phase)
            phase.require()
            transactions.require_phase_unchanged(phase.scope, checkpoint)
        phase.require_rolled_back()
        with storage.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_fixed_getters_share_visit_check_and_owned_write_ends_the_segment(self):
        storage = self.run_storage()
        with storage.write("participant.fixed_reads") as entered:
            session, scope = entered.session, entered.scope
            phase = session.transactions._storage_phase
            before = phase.clock_segment()
            head = session.events.head_sequence()
            native_method = "checkpoint" if self.dialect == "sqlite" else "_observe"
            if self.dialect == "sqlite":
                self.assertIsNotNone(session.transactions._phase_guard)
                self.assertTrue(session.transactions._phase_guard_active)
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with (
                patch.object(phase, native_method, wraps=getattr(phase, native_method)) as native,
                meter.enabled(),
                meter.measure("fixed_getters"),
            ):
                for _ in range(20):
                    self.assertEqual(
                        phase._read_records.read("fixture.head", session.events.head_sequence), head
                    )
                    checkpoint = phase.read_checkpoint(scope)
                    phase.require_read_unchanged(scope, checkpoint)
                native.assert_not_called()
            if self.dialect == "sqlite":
                # The first head read is SQL; all remaining stamps and hits are local.
                self.assertEqual(
                    meter.report()["windows"]["fixed_getters"]["product"]["execute"], 1
                )
            event = self.append(entered, owned=True)
            self.assertNotEqual(phase.clock_segment(), before)
            self.assertEqual(
                phase._read_records.read("fixture.head", session.events.head_sequence),
                event.sequence,
            )
        with self.assertRaises(TransactionScopeError):
            phase.clock_segment()
        with storage.read("participant.next_visit") as entered:
            self.assertEqual(entered.session.events.get_event(event.id), event)
            self.assertNotEqual(entered.session.transactions._storage_phase.clock_segment(), before)

    def test_callback_boundary_does_not_acknowledge_mutation_after_cached_read(self):
        storage = self.run_storage()
        with storage.read("participant.head") as entered:
            before = entered.session.events.head_sequence()
        with (
            self.assertRaises(TransactionScopeError),
            storage.write("participant.callback_read") as entered,
        ):
            phase, scope = entered.session.transactions._storage_phase, entered.scope
            self.assertEqual(
                phase._read_records.read("fixture.head", entered.session.events.head_sequence),
                before,
            )
            original = phase.checkpoint(scope)
            event = self.append(entered)
            # The external participant has not returned through its checkpoint.
            # No getter acknowledges its mutation; that return must reject it.
            phase.require_unchanged(scope, original)
        entered.require_rolled_back()
        with storage.read("participant.rollback") as entered:
            self.assertEqual(entered.session.events.head_sequence(), before)
            self.assertIsNone(entered.session.events.get_event(event.id))


class SQLiteParticipantLifetimeTests(ParticipantLifetimeContract, TestCase):
    dialect = "sqlite"
    setUp = test_history.SQLiteStorageHistoryTests.setUp
    provider = test_history.SQLiteStorageHistoryTests.provider


class PostgreSQLParticipantLifetimeTests(ParticipantLifetimeContract, PostgreSQLRestoreFixture):
    dialect = "postgresql"


class MySQLParticipantLifetimeTests(ParticipantLifetimeContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleParticipantLifetimeTests(ParticipantLifetimeContract, OracleRestoreFixture):
    dialect = "oracle"

    def test_foreign_process_write_invalidates_completion_not_snapshot_identity(self):
        import json
        import subprocess
        import sys

        storage = self.run_storage()
        code = """
import json, sys
from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
try:
    values = json.load(sys.stdin)
    password = values.pop('password')
    destination = OracleDestination(**values, password=lambda: password)
    with open_connection(destination) as connection:
        transactions = OracleUnitOfWork(connection)
        with transactions.transaction():
            event = OracleEventStore(connection, transactions).append(
                event_type='fixture.foreign_process', source='fixture', actor_id=None, payload={})
    print(json.dumps(dict(id=event.id, sequence=event.sequence)))
except BaseException:
    raise SystemExit(1) from None
"""
        # Generated disposable credentials travel only through a private pipe;
        # they are never arguments, logged output, or retained fixture artifacts.
        destination = self.runtime
        credentials = dict(
            host=destination.host,
            port=destination.port,
            service_name=destination.service_name,
            user=destination.user,
            namespace=destination.namespace,
            local_tcp=True,
            password=destination.password(),
        )
        with storage.provider.phase_session(
            readonly=True, expected_history=storage.history
        ) as owner:
            with owner.admitted_read_with_completion() as (session, _, completion):
                phase = session.transactions._storage_phase
                before = phase._read_records.read("fixture.head", session.events.head_sequence)
                checkpoint = phase.checkpoint(None)
                child = subprocess.run(
                    [sys.executable, "-c", code],
                    input=json.dumps(credentials),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(child.returncode, 0, "isolated canonical writer failed")
                event = json.loads(child.stdout)
                self.assertGreater(event["sequence"], before)
                phase.require_unchanged(
                    None, checkpoint
                )  # Local identity is not foreign-write proof.
                self.assertEqual(
                    phase._read_records.read("fixture.head", session.events.head_sequence), before
                )
                self.assertIsNone(session.events.get_event(event["id"]))
            self.assertFalse(
                completion.unchanged()
            )  # Independent currentness refuses stale release proof.
            with owner.admitted_read() as (session, _):
                self.assertEqual(session.events.head_sequence(), event["sequence"])
                self.assertIsNotNone(session.events.get_event(event["id"]))


class SQLServerParticipantLifetimeTests(ParticipantLifetimeContract, SQLServerRestoreFixture):
    dialect = "sqlserver"

    def test_owned_writer_completion_does_not_requery_transaction_state(self):
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        provider = self.provider()
        for abort in (False, True):
            with self.subTest(abort=abort), provider.session() as session:
                with patch.object(
                    unit_of_work, "in_transaction", wraps=unit_of_work.in_transaction
                ) as status:
                    try:
                        with session.transaction() as scope:
                            event = self.append(SimpleNamespace(session=session))
                            status.reset_mock()
                            if abort:
                                raise ValueError("ordinary body error")
                    except ValueError as error:
                        self.assertTrue(abort)
                        self.assertEqual(str(error), "ordinary body error")
                    status.assert_not_called()
                self.assertEqual(scope.outcome, "rolled_back" if abort else "committed")
            with provider.session(readonly=True) as reader, reader.read_snapshot():
                self.assertEqual(reader.events.get_event(event.id), None if abort else event)

    def test_owned_snapshot_combines_idle_admission_with_begin(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads, unit_of_work

        provider = self.provider()
        with provider.session(readonly=True) as session:
            checked, commands, original = [], [], unit_of_work.in_transaction
            control = fixed_reads._control

            def status(connection):
                if connection is session.transactions._connection:
                    checked.append(True)
                return original(connection)

            def submitted(connection, statement):
                if connection is session.transactions._connection:
                    commands.append(statement)
                return control(connection, statement)

            for observed in (False, True):
                checked.clear()
                commands.clear()
                snapshot = (
                    session.transactions.observed_read_snapshot
                    if observed
                    else session.read_snapshot
                )
                with (
                    self.subTest(observed=observed),
                    patch.object(unit_of_work, "in_transaction", status),
                    patch.object(fixed_reads, "_control", submitted),
                    snapshot(),
                ):
                    session.history.current()
                self.assertEqual(checked, [])
                self.assertEqual(len(commands), 2)
                self.assertIn("BEGIN TRANSACTION", commands[0])
                self.assertIn("ROLLBACK TRANSACTION", commands[1])

    def test_ordinary_snapshot_reuses_profile_but_reaudits_after_maintenance(self):
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            session.history.current()
        original = provider.connections._structural_profile
        self.assertIsNotNone(original)
        with patch.object(
            unit_of_work, "change_tracking_eligible", wraps=unit_of_work.change_tracking_eligible
        ) as audit:
            for _ in range(3):
                with provider.session(readonly=True) as session, session.read_snapshot():
                    session.history.current()
                    session.transactions._observation_witness()
            audit.assert_not_called()
            self.namespace.provision_runtime_access()
            audit.reset_mock()
            with provider.session(readonly=True) as session, session.read_snapshot():
                session.history.current()
            self.assertGreater(audit.call_count, 0)
        self.assertNotEqual(provider.connections._structural_profile, original)

    def test_observed_snapshot_lost_begin_never_speculates_rollback(self):
        self._assert_observed_control_failure(at_end=False)

    def test_observed_snapshot_lost_cleanup_withholds_release(self):
        self._assert_observed_control_failure(at_end=True)

    def test_observed_snapshot_body_error_keeps_clean_owner_reusable(self):
        provider = self.provider()
        with provider.session(readonly=True) as session:
            with (
                self.assertRaisesRegex(ValueError, "ordinary body error"),
                session.transactions.observed_read_snapshot(),
            ):
                raise ValueError("ordinary body error")
            self.assertFalse(session.transactions._read_retired)
            self.assertFalse(session.transactions._uncertain)
            self.assertEqual(session.transactions._owned_connection._session_locks, set())
            with session.transactions.observed_read_snapshot():
                session.transactions._require_read_snapshot()

    def _assert_observed_control_failure(self, *, at_end):
        from branespace.data_layer.sqlserver.transactions import fixed_reads
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        provider, commands, released = self.provider(), [], []
        control = fixed_reads._control

        def lose_reply(connection, statement):
            result = control(connection, statement)
            if connection is session.transactions._connection:
                commands.append(statement)
                if len(commands) == (2 if at_end else 1):
                    raise OSError("synthetic lost snapshot control reply")
            return result

        with (
            self.assertRaises(
                TransactionOutcomeUnknownError if at_end else ConversationStorageError
            ),
            provider.session(readonly=True) as session,
            patch.object(fixed_reads, "_control", lose_reply),
        ):
            with session.transactions.observed_read_snapshot():
                pass
            released.append(True)
        self.assertEqual(released, [])
        self.assertEqual(len(commands), 2 if at_end else 1)
        self.assertTrue(session.transactions._uncertain)
        self.assertTrue(session.transactions._read_retired)

    def test_observed_snapshot_refuses_foreign_begin_without_rolling_it_back(self):
        from pyodbc import Error

        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions import fixed_reads
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        provider, observed = self.provider(), []
        control = fixed_reads._control

        def foreign_begin(connection, statement):
            if connection is session.transactions._connection and "BEGIN TRANSACTION" in statement:
                control(connection, "BEGIN TRANSACTION")
                before = row(
                    connection, "SELECT CURRENT_TRANSACTION_ID() AS id,@@TRANCOUNT AS depth"
                )
                try:
                    return control(connection, statement)
                except Error:
                    after = row(
                        connection, "SELECT CURRENT_TRANSACTION_ID() AS id,@@TRANCOUNT AS depth"
                    )
                    observed.append((before, after))
                    raise
            return control(connection, statement)

        with (
            self.assertRaises(ConversationStorageError),
            provider.session(readonly=True) as session,
            patch.object(fixed_reads, "_control", foreign_begin),
            session.transactions.observed_read_snapshot(),
        ):
            self.fail("foreign transaction was admitted")
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][0], observed[0][1])
        self.assertEqual(observed[0][0]["depth"], 1)

    def test_lost_commit_completion_keeps_unknown_and_the_committed_event(self):
        self._assert_lost_completion(abort=False)

    def test_lost_rollback_completion_keeps_unknown_and_no_event(self):
        self._assert_lost_completion(abort=True)

    def _assert_lost_completion(self, *, abort):
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        provider, executed, original = self.provider(), [], unit_of_work.execute
        statement = "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION" if abort else "COMMIT TRANSACTION"

        def lost_completion(connection, sql, *args, **kwargs):
            result = original(connection, sql, *args, **kwargs)
            if connection is session.transactions._connection and sql == statement:
                executed.append(True)
                raise OSError("synthetic lost native completion")
            return result

        with (
            self.assertRaises(TransactionOutcomeUnknownError),
            provider.session() as session,
            patch.object(unit_of_work, "execute", lost_completion),
            session.transaction() as scope,
        ):
            event = self.append(SimpleNamespace(session=session))
            if abort:
                raise ValueError("ordinary body error")
        self.assertEqual(executed, [True])
        self.assertEqual(scope.outcome, "unknown")
        with provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.events.get_event(event.id), None if abort else event)

    def test_unchanged_owned_read_checks_do_not_poll_native_state(self):
        from branespace.data_layer.sqlserver.database.statements import row

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            transactions = session.transactions
            transactions._require_read_snapshot()
            with meter.enabled(), meter.measure("unchanged_native_state"):
                for _ in range(20):
                    transactions._require_read_snapshot()
            self.assertTrue(meter.report()["valid"])
            self.assertEqual(meter.report()["calls"], [])
            row(session._connection, "SELECT 1 AS value")
            with meter.enabled(), meter.measure("after_native_activity"):
                for _ in range(20):
                    transactions._require_read_snapshot()
            self.assertEqual(
                meter.report()["windows"]["after_native_activity"]["product"]["execute"], 1
            )

    def test_raw_read_transaction_replacement_is_still_rejected(self):
        provider = self.provider()
        with (
            self.assertRaises(TransactionScopeError),
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            cursor = session._connection.cursor()
            try:
                cursor.execute("ROLLBACK TRANSACTION; BEGIN TRANSACTION")
                while cursor.nextset():
                    pass
                session.transactions._require_read_snapshot()
            finally:
                cursor.close()

    def test_fixed_fact_exit_rejects_native_dml_rolled_back_to_savepoint(self):
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.transactions.observations import fixed_currentness_acquisition

        storage = self.run_storage()
        released = []
        with self.assertRaises(TransactionScopeError):
            with fixed_currentness_acquisition(
                storage.provider, history=storage.history, dialect=self.dialect
            ) as (session, _, _):
                execute(session._connection, "SAVE TRANSACTION fixed_read_probe")
                execute(
                    session._connection,
                    "UPDATE oauth_resource_use_global "
                    "SET last_sequence=last_sequence WHERE singleton=1",
                )
                execute(session._connection, "ROLLBACK TRANSACTION fixed_read_probe")
            released.append(True)
        self.assertEqual(released, [])

    def test_caught_statement_failure_revalidates_once_before_more_work(self):
        from pyodbc import Error

        from branespace.data_layer.sqlserver.database.statements import row

        provider = self.provider()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with provider.session() as session, session.transaction() as scope:
            event = self.append(SimpleNamespace(session=session))
            with self.assertRaises(Error):
                row(session._connection, "RAISERROR('synthetic recoverable failure',16,1)")
            with meter.enabled(), meter.measure("after_failure"):
                for _ in range(20):
                    session.transactions.require_active(scope)
            self.assertEqual(meter.report()["windows"]["after_failure"]["product"]["execute"], 1)
            following = self.append(SimpleNamespace(session=session))
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(event.id), event)
            self.assertEqual(session.events.get_event(following.id), following)

    def test_caught_native_abort_cannot_leak_a_later_autocommit_write(self):
        self._assert_native_abort_prevents_following_write(late=False)

    def test_late_native_abort_is_observed_before_a_following_write(self):
        self._assert_native_abort_prevents_following_write(late=True)

    def _assert_native_abort_prevents_following_write(self, *, late):
        from pyodbc import Error

        from branespace.data_layer.sqlserver.database.statements import row

        provider = self.provider()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.assertRaises(TransactionOutcomeUnknownError),
            provider.session() as session,
            session.transaction(),
        ):
            event = self.append(SimpleNamespace(session=session))
            with self.assertRaises(Error):
                row(
                    session._connection,
                    ("SELECT 1 AS value; " if late else "")
                    + "SET XACT_ABORT ON; SELECT CONVERT(int,'invalid') AS value",
                )
            with (
                meter.enabled(),
                meter.measure("rejected_write"),
                self.assertRaises(TransactionScopeError),
            ):
                self.append(SimpleNamespace(session=session))
            raise TransactionScopeError("native failure was caught by the caller")
        self.assertTrue(meter.report()["valid"])
        self.assertEqual(meter.report()["windows"]["rejected_write"]["product"]["execute"], 1)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))

    def test_raw_transaction_replacement_is_rejected_before_more_work(self):
        provider = self.provider()
        rejected = False
        with (
            self.assertRaises(TransactionOutcomeUnknownError),
            provider.session() as session,
            session.transaction() as scope,
        ):
            event = self.append(SimpleNamespace(session=session))
            with session._connection.cursor() as cursor:
                cursor.execute("ROLLBACK TRANSACTION")
                cursor.execute("BEGIN TRANSACTION")
            try:
                session.transactions.require_active(scope)
            except TransactionScopeError:
                rejected = True
                raise
        self.assertTrue(rejected)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(event.id))
