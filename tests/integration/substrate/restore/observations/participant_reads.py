"""Check snapshot lifetime and fixed-fact custody across selected storage providers."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class ParticipantReadContract:
    """Check snapshot lifetime and fixed-fact custody across selected storage providers."""

    def test_admitted_read_owns_one_snapshot_and_next_read_sees_committed_changes(self):
        from branespace.data_layer.common.transactions.fact_readers import read_committed_revision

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
        from branespace.data_layer.common.transactions.fact_readers import read_committed_revision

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
        from branespace.data_layer.common.transactions.observations import (
            fixed_currentness_acquisition,
        )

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
        from branespace.data_layer.common.transactions.observations import (
            fixed_currentness_acquisition,
        )

        storage = self.run_storage()
        provider = storage.provider
        from branespace.data_layer.common.transactions import fact_readers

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
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.data_layer.common.transactions.observations import (
            retained_currentness_acquisition,
        )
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
        from branespace.data_layer.common.transactions.observations import (
            fixed_currentness_acquisition,
        )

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
