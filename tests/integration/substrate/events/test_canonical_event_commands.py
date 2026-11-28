"""Fixed single-event commands over each actual selected Core adapter."""

import sys
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.canonical_commands import event_commands
from branespace.kernel.domain.substrate.events import Event, EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.events import CanonicalEventAppend
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class CanonicalEventCommandContract:
    def test_stored_event_decode_reuse_ends_with_the_selected_native_phase(self):
        provider, history = self.selected()
        event = provider.append_canonical_event(
            CanonicalEventAppend(
                history, "fixture.canonical.append", None, "fixture.canonical", {"items": ["safe"]}
            )
        )
        decode = event_commands._decode_stored_event.__code__
        previous, seen = sys.getprofile(), []

        def counted(frame, kind, argument):
            if (
                kind == "call"
                and frame.f_code is decode
                and frame.f_locals["columns"][1] == event.id
            ):
                seen.append(True)
            if previous is not None:
                previous(frame, kind, argument)

        # A replaced decoder intentionally loses memo eligibility. Observe its
        # actual execution without changing the program under this test.
        sys.setprofile(counted)
        try:
            for _ in range(2):
                with (
                    provider.phase_session(readonly=True, expected_history=history) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    phase_decode = event_commands._event_decoding.get()
                    self.assertIsNotNone(phase_decode)
                    acquired = len(seen)  # Admission itself has a separate, fresh decode lifetime.
                    # Set reads fetch current bytes even if an event-id getter
                    # has another, canonical immutable-prefix optimization.
                    first = session.events.list_events_by_type(event_types=(event.event_type,))
                    first[0].payload["items"]._values = ("changed-by-consumer",)
                    fresh = session.events.list_events_by_type(event_types=(event.event_type,))
                    self.assertEqual(fresh, (event,))
                    self.assertEqual(len(seen), acquired + 1)
                self.assertTrue(phase_decode._closed)
                self.assertFalse(phase_decode._rows._entries)
                self.assertIsNone(event_commands._event_decoding.get())
        finally:
            sys.setprofile(previous)

    def test_every_append_and_caller_event_still_rejects_raw_secret_payloads(self):
        provider, history = self.selected()
        fields = dict(
            event_type="fixture.canonical.append",
            actor_id=None,
            source="fixture.canonical",
            payload={"access_token": "fixture-raw-value"},
        )
        with self.assertRaises(EventValidationError):
            Event(sequence=1, id=str(uuid4()), created_at="2026-11-15T00:00:00Z", **fields)
        with self.assertRaises(EventValidationError):
            CanonicalEventAppend(history, **fields)
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            with self.assertRaises(EventValidationError):
                session.events.append(**fields)
            with self.assertRaises(EventValidationError):
                session.events.append_in_current_transaction(scope=scope, **fields)
        self.assertEqual(self.events(provider), ())

    def selected(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        return provider, history

    def events(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=("fixture.canonical.append",))

    def test_fixed_append_preserves_receipt_and_failure_boundaries(self):
        provider, history = self.selected()
        payload = {"values": ["original"]}
        command = CanonicalEventAppend(
            history, "fixture.canonical.append", None, "fixture.canonical", payload
        )
        payload["values"].append("later")
        written = provider.append_canonical_event(command)
        self.assertEqual(written.payload["values"], ["original"])
        self.assertEqual(self.events(provider), (written,))

        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with self.assertRaises((CoreStorageUnavailable, TransactionScopeError)):
            provider.append_canonical_event(replace(command, expected_history=foreign))
        self.assertEqual(self.events(provider), (written,))

        writer = event_commands._writer

        @contextmanager
        def changed_history(*args, **options):
            with writer(*args, **options) as owner:
                owner._session._expected_history = foreign
                yield owner

        with (
            patch.object(event_commands, "_writer", changed_history),
            self.assertRaises(TransactionScopeError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(self.events(provider), (written,))

        acquire = event_commands._acquire

        def changed_acquisition(owner, **options):
            observation = acquire(owner, **options)
            owner._session.events.append(
                event_type=command.event_type,
                actor_id=command.actor_id,
                source=command.source,
                payload={"unowned": True},
            )
            return observation

        with (
            patch.object(event_commands, "_acquire", changed_acquisition),
            self.assertRaises(TransactionScopeError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(self.events(provider), (written,))

        append = event_commands._append

        def lost_acknowledgement(*args, **options):
            append(*args, **options)
            raise TransactionOutcomeUnknownError("commit acknowledgement lost")

        with (
            patch.object(event_commands, "_append", lost_acknowledgement),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(len(self.events(provider)), 2)

        @contextmanager
        def failed_cleanup(*args, **options):
            with writer(*args, **options) as owner:
                yield owner
            raise RuntimeError("writer cleanup lost")

        with (
            patch.object(event_commands, "_writer", failed_cleanup),
            self.assertRaises(TransactionCommittedCleanupError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(len(self.events(provider)), 3)
        final = provider.append_canonical_event(command, wait_for_locks=False)
        self.assertEqual(self.events(provider)[-1], final)
        self.assertEqual(len(self.events(provider)), 4)

    def test_cleanup_error_cannot_erase_an_acknowledged_commit(self):
        provider, history = self.selected()
        writer = event_commands._writer

        @contextmanager
        def failed_cleanup(*args, **options):
            with writer(*args, **options) as owner:
                yield owner
            raise TransactionOutcomeUnknownError("cleanup reported an uncertain outcome")

        command = CanonicalEventAppend(
            history, "fixture.canonical.append", None, "fixture.canonical", {}
        )
        with (
            patch.object(event_commands, "_writer", failed_cleanup),
            self.assertRaises(TransactionCommittedCleanupError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(len(self.events(provider)), 1)

    def test_false_physical_completion_never_returns_or_retries_a_committed_append(self):
        provider, history = self.selected()
        phase_session = type(provider).phase_session
        for missing in (False, True):
            with self.subTest(missing=missing):
                modes = []
                before = self.events(provider)
                command = CanonicalEventAppend(
                    history,
                    "fixture.canonical.append",
                    None,
                    "fixture.canonical",
                    {"missing_cleanup_receipt": missing},
                )

                @contextmanager
                def false_completion(selected, *, missing=missing, modes=modes, **options):
                    readonly = options.get("readonly", False)
                    modes.append(readonly)
                    with phase_session(selected, **options) as owner:
                        yield owner
                    if missing:
                        del owner._session._fact_cleanup_receipt
                    else:
                        owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

                with (
                    patch.object(type(provider), "phase_session", false_completion),
                    self.assertRaises(TransactionCommittedCleanupError),
                ):
                    provider.append_canonical_event(command)
                self.assertEqual(modes, [False])
                after = self.events(provider)
                self.assertEqual(len(after), len(before) + 1)
                self.assertEqual(after[-1].payload, command.payload)

    def test_success_uses_one_writer_and_no_independent_receipt_snapshot(self):
        provider, history = self.selected()
        phase_session = type(provider).phase_session
        acquisitions = []

        @contextmanager
        def record_acquisition(selected, **options):
            acquisitions.append(options.get("readonly", False))
            with phase_session(selected, **options) as owner:
                yield owner

        command = CanonicalEventAppend(
            history, "fixture.canonical.append", None, "fixture.canonical", {"one_operation": True}
        )
        with patch.object(type(provider), "phase_session", record_acquisition):
            written = provider.append_canonical_event(command)
        self.assertEqual(acquisitions, [False])
        self.assertEqual(self.events(provider), (written,))

    def test_admitted_readback_keeps_original_writer_and_rejects_mutation(self):
        from importlib import import_module

        provider, history = self.selected()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_readback_transaction() as (session, scope, observed),
        ):
            self.assertIsNotNone(scope)
            self.assertEqual(observed, history)
            session.require_participants(scope)
            original_events = session.events.list_events()
            phase = session.transactions._storage_phase
        with self.assertRaises(TransactionScopeError):
            phase.require_scope(scope)
        for mutation in ("raw", "acknowledged", "savepoint_rollback"):
            with self.subTest(mutation=mutation):
                reached = []
                with (
                    self.assertRaises(TransactionScopeError),
                    provider.phase_session(expected_history=history) as owner,
                    owner.admitted_readback_transaction() as (session, scope, _),
                ):
                    adapter = type(session).__module__.split(".")[2]

                    def execute(statement, *, adapter=adapter, connection=session._connection):
                        if adapter in {"sqlite", "postgresql"}:
                            connection.execute(statement).close()
                        else:
                            import_module(
                                f"branespace.data_layer.{adapter}.database.statements"
                            ).execute(connection, statement)

                    if mutation == "savepoint_rollback":
                        execute(
                            "SAVE TRANSACTION readback_probe"
                            if adapter == "sqlserver"
                            else "SAVEPOINT readback_probe"
                        )
                    session.events.append(
                        event_type="fixture.readback.mutation",
                        actor_id=None,
                        source="fixture",
                        payload={},
                    )
                    reached.append(True)
                    if mutation == "acknowledged":
                        session.transactions.accept_phase_owned_writes(scope)
                    if mutation == "savepoint_rollback":
                        execute(
                            "ROLLBACK TRANSACTION readback_probe"
                            if adapter == "sqlserver"
                            else "ROLLBACK TO readback_probe"
                        )
                        if adapter not in {"oracle", "sqlserver"}:
                            execute("RELEASE SAVEPOINT readback_probe")
                self.assertEqual(reached, [True])
                with provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.events.list_events(), original_events)
        # A rejected readback does not poison unrelated future writer owners.
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_readback_transaction() as (session, _, observed),
        ):
            self.assertEqual(observed, history)
            self.assertEqual(session.events.list_events(), original_events)


class SQLiteCanonicalEventCommandTests(CanonicalEventCommandContract, unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = initialized_home(Path(directory))
        self.selected_provider = sqlite_storage_provider(self.home)

    def provider(self):
        return self.selected_provider

    def test_two_closed_appends_wait_before_checkout_and_leave_room_for_a_snapshot(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing

        from branespace.data_layer.sqlite.transactions import write_queue
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        provider, history = self.selected()
        resources = SQLiteConnectionOwner(provider.path, expected_history=history)
        self.addCleanup(resources.close)
        provider = replace(provider, expected_history=history, connection_owner=resources)
        event_type = "fixture.canonical.append"

        def append(index):
            command = CanonicalEventAppend(history, event_type, None, "fixture", {"index": index})
            return provider.append_canonical_event(command)

        key = str(provider.path.resolve())
        native_queue = write_queue._registry
        physical_queue = resources._owner._condition
        with (
            closing(sqlite3.connect(provider.path, isolation_level=None)) as holder,
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            holder.execute("BEGIN IMMEDIATE")
            try:
                first = workers.submit(append, 1)
                with native_queue.condition:
                    self.assertTrue(
                        native_queue.condition.wait_for(
                            lambda: key in native_queue.entries, timeout=2
                        )
                    )
                second = workers.submit(append, 2)
                with physical_queue:
                    self.assertTrue(
                        physical_queue.wait_for(
                            lambda: resources.state().root_waiters == 1, timeout=2
                        )
                    )
                    self.assertEqual((resources.state().roots, resources.state().owned), (1, 1))
                with (
                    provider.session(readonly=True, wait_for_locks=False) as session,
                    session.read_snapshot(),
                ):
                    self.assertEqual(
                        session.events.list_events_by_type(event_types=(event_type,)), ()
                    )
                    self.assertEqual(resources.state().root_waiters, 1)
                self.assertFalse(first.done() or second.done())
            finally:
                holder.execute("ROLLBACK")
            receipts = tuple(future.result(timeout=5) for future in (first, second))

        self.assertEqual(self.events(provider), receipts)
        self.assertEqual([receipt.payload["index"] for receipt in receipts], [1, 2])
        self.assertLess(receipts[0].sequence, receipts[1].sequence)
        with native_queue.condition:
            self.assertNotIn(key, native_queue.entries)
        state = resources.state()
        self.assertEqual((state.active, state.root_waiters, state.cleanup_failures), (0, 0, 0))

    def test_optional_append_uses_nonblocking_writer_admission(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        provider, history = self.selected()
        command = CanonicalEventAppend(history, "fixture.canonical.append", None, "fixture", {})
        admission = SQLiteUnitOfWork._writer_queue
        modes = []

        def inspect(owner, *, defer_unstarted=False):
            modes.append(defer_unstarted)
            return admission(owner, defer_unstarted=defer_unstarted)

        with patch.object(SQLiteUnitOfWork, "_writer_queue", inspect):
            optional = provider.append_canonical_event(command, wait_for_locks=False)
            ordinary = provider.append_canonical_event(command)
        self.assertEqual(modes, [True, False])
        self.assertEqual(self.events(provider), (optional, ordinary))

    def test_lost_native_commit_acknowledgement_does_not_replay_or_report_rollback(self):
        import sqlite3

        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        provider, history = self.selected()
        execute = SQLiteUnitOfWork._execute_owned_transaction
        commits = []

        def lose_commit_ack(manager, statement):
            result = execute(manager, statement)
            if statement == "COMMIT":
                commits.append(statement)
                raise sqlite3.OperationalError("synthetic lost commit acknowledgement")
            return result

        command = CanonicalEventAppend(
            history, "fixture.canonical.append", None, "fixture.canonical", {"lost_ack": True}
        )
        with (
            patch.object(SQLiteUnitOfWork, "_execute_owned_transaction", lose_commit_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            provider.append_canonical_event(command)
        self.assertEqual(commits, ["COMMIT"])
        self.assertEqual(len(self.events(provider)), 1)


class PostgreSQLCanonicalEventCommandTests(CanonicalEventCommandContract, PostgreSQLRestoreFixture):
    pass


class MySQLCanonicalEventCommandTests(CanonicalEventCommandContract, MySQLRestoreFixture):
    pass


class OracleCanonicalEventCommandTests(CanonicalEventCommandContract, OracleRestoreFixture):
    pass


class SQLServerCanonicalEventCommandTests(CanonicalEventCommandContract, SQLServerRestoreFixture):
    pass
