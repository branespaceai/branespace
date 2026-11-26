from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    Job,
    JobState,
    MoveState,
    RunState,
    RuntimeValidationError,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.extensions.runtime import RuntimeAllocation, read_job_and_run
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class RuntimeServiceTests(unittest.TestCase):
    def test_create_job_persists_and_appends_event_in_one_transaction(self) -> None:
        store = FakeRuntimeStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = RuntimeService(runtime=store, events=events, transactions=transactions)

        job = service.create_job(
            job_type="user.request",
            payload={"prompt": "hello"},
            actor_id="user",
        )

        self.assertEqual(job.id, "job-1")
        self.assertEqual(job.state, JobState.QUEUED)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(events.appended[0]["event_type"], "kernel.job.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "job_id": "job-1",
                "job_type": "user.request",
                "state": "queued",
                "payload": {"prompt": "hello"},
            },
        )

    def test_invalid_job_transition_rolls_back_and_does_not_append_event(self) -> None:
        store = FakeRuntimeStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = RuntimeService(runtime=store, events=events, transactions=transactions)
        job = service.create_job(job_type="user.request", payload={}, actor_id=None)
        events.appended.clear()
        transactions.calls.clear()

        with self.assertRaises(RuntimeValidationError):
            service.transition_job(
                job_id=job.id,
                state=JobState.COMPLETED,
                actor_id="system",
            )

        self.assertEqual(store.jobs[job.id].state, JobState.QUEUED)
        self.assertEqual(events.appended, [])
        self.assertEqual(transactions.calls, ["begin", "rollback"])

    def test_transition_job_normalizes_string_state_before_store_update(self) -> None:
        store = FakeRuntimeStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = RuntimeService(runtime=store, events=events, transactions=transactions)
        job = service.create_job(job_type="user.request", payload={}, actor_id=None)

        updated_job = service.transition_job(
            job_id=job.id,
            state="running",  # type: ignore[arg-type]
            actor_id="system",
        )

        self.assertIs(updated_job.state, JobState.RUNNING)
        self.assertIs(store.last_update_state, JobState.RUNNING)
        self.assertEqual(events.appended[-1]["payload"]["to_state"], "running")

    def test_transition_job_rejects_invalid_string_state_before_transaction(self) -> None:
        store = FakeRuntimeStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = RuntimeService(runtime=store, events=events, transactions=transactions)
        service.create_job(job_type="user.request", payload={}, actor_id=None)
        transactions.calls.clear()
        events.appended.clear()

        with self.assertRaises(RuntimeValidationError):
            service.transition_job(
                job_id="job-1",
                state="started",  # type: ignore[arg-type]
                actor_id="system",
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(events.appended, [])

    def test_all_current_transaction_methods_require_active_scope(self) -> None:
        store = FakeRuntimeStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = RuntimeService(runtime=store, events=events, transactions=transactions)
        operations = {
            "create_job": lambda: service.create_job_in_current_transaction(
                scope=None,
                job_type="user.request",
                payload={},
                actor_id=None,
            ),
            "transition_job": lambda: service.transition_job_in_current_transaction(
                scope=None,
                job_id="job-1",
                state=JobState.RUNNING,
                actor_id=None,
            ),
            "create_run": lambda: service.create_run_in_current_transaction(
                scope=None,
                job_id="job-1",
                actor_id=None,
            ),
            "transition_run": lambda: service.transition_run_in_current_transaction(
                scope=None,
                run_id="run-1",
                state="running",
                actor_id=None,
            ),
            "create_move": lambda: service.create_move_in_current_transaction(
                scope=None,
                run_id="run-1",
                move_type="model.infer",
                payload={},
                actor_id=None,
            ),
            "transition_move": lambda: service.transition_move_in_current_transaction(
                scope=None,
                move_id="move-1",
                state="running",
                actor_id=None,
            ),
        }

        for name, operation in operations.items():
            with self.subTest(method=name), self.assertRaises(TransactionScopeError):
                operation()

        self.assertEqual(store.jobs, {})
        self.assertEqual(events.appended, [])


class FakeRuntimeStore:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.last_update_state: JobState | None = None

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job:
        job = Job(
            id=f"job-{len(self.jobs) + 1}",
            job_type=job_type,
            state=JobState.QUEUED,
            payload=dict(payload),
            created_at="2026-06-09T00:00:00.000Z",
            updated_at="2026-06-09T00:00:00.000Z",
        )
        self.jobs[job.id] = job
        return job

    def get_job(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def update_job_state(self, *, job_id: str, state: JobState) -> Job:
        self.last_update_state = state
        job = self.jobs[job_id]
        updated = Job(
            id=job.id,
            job_type=job.job_type,
            state=state,
            payload=job.payload,
            created_at=job.created_at,
            updated_at="2026-06-09T00:00:01.000Z",
        )
        self.jobs[job_id] = updated
        return updated


class FakeEventAppender:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self.appended.append(
            {
                "event_type": event_type,
                "actor_id": actor_id,
                "source": source,
                "payload": dict(payload),
            }
        )
        return Event(
            sequence=len(self.appended),
            id=f"event-{len(self.appended)}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=dict(payload),
            created_at="2026-06-09T00:00:00.000Z",
        )


class FakeTransactionManager:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self._active_scopes: set[TransactionScope] = set()

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        scope = TransactionScope()
        self.calls.append("begin")
        self._active_scopes.add(scope)
        try:
            yield scope
        except Exception:
            self.calls.append("rollback")
            raise
        else:
            self.calls.append("commit")
        finally:
            self._active_scopes.discard(scope)

    def require_active(self, scope: TransactionScope | None) -> None:
        if scope is None or scope not in self._active_scopes:
            raise TransactionScopeError("active transaction scope required")


if __name__ == "__main__":
    unittest.main()


class InitialMoveContract:
    def test_observed_terminal_prefix_cannot_replace_durable_parent_payloads(self):
        from dataclasses import replace

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider, history = self.selected()
        allocation = RuntimeAllocation()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocation)
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            before = session.runtime.single_move_rows(allocation.job.id)
            events = session.events.list_events_for_job_or_run(
                job_id=before.job.id, run_id=before.run.id
            )

        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.runtime_commands.finish_observed_single_move(
                scope=scope,
                job_id=before.job.id,
                run_id=before.run.id,
                move_id=before.move.id,
                expected_records=(
                    replace(before.job, payload={"foreign": True}),
                    before.run,
                    before.move,
                ),
                job_state=JobState.COMPLETED,
                run_state=RunState.COMPLETED,
                move_state=MoveState.COMPLETED,
                job_actor="fixture.submitter",
                run_actor="fixture.worker",
            )
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(session.runtime.single_move_rows(allocation.job.id), before)
            self.assertEqual(
                session.events.list_events_for_job_or_run(
                    job_id=before.job.id, run_id=before.run.id
                ),
                events,
            )

    def selected(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(session.admitted_history)
        return provider, history

    def start(self, session, scope, allocation):
        result = session.runtime_commands.initialize_first_move(
            allocation,
            scope=scope,
            job_type="fixture.job",
            move_type="fixture.move",
            job_payload={"marker": "雪"},
            move_payload={"choice": [3, 7]},
            job_actor="fixture.submitter",
            run_actor="fixture.worker",
        )
        self.assertIs(result, True)

    def test_move_receipt_reads_its_actual_parents_and_exact_moves_in_one_call(self):
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.kernel.ports.extensions.runtime import RuntimeAllocation
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider, history = self.selected()
        allocated = RuntimeAllocation()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocated)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.runtime
            job = store.get_job(allocated.job.id)
            run = store.get_run(allocated.run.id)
            move = store.get_move(allocated.move.id)
            missing = str(uuid4())
            with meter.enabled(), meter.measure("receipt"):
                self.assertEqual(
                    store.get_job_run_moves(job.id, run.id, (missing, move.id)),
                    (job, run, (None, move)),
                )
            with meter.enabled(), meter.measure("prefix"):
                self.assertEqual(
                    store.get_job_run_moves(job.id, run.id, prefix_limit=2), (job, run, (move,))
                )
            self.assertEqual(
                store.get_job_run_moves(missing, missing, prefix_limit=1), (None, None, ())
            )
            with patch.object(store, "get_move", wraps=store.get_move):
                self.assertIs(store.get_job_run_moves(job.id, run.id, (move.id,)), NotImplemented)
        for window in ("receipt", "prefix"):
            self.assertEqual(meter.report()["windows"][window]["product"]["execute"], 1)

    def test_initial_lifecycle_writes_six_ordered_facts_and_independent_parents(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider, history = self.selected()
        allocated = RuntimeAllocation()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        kinds = (
            JOB_CREATED_EVENT_TYPE,
            JOB_STATE_CHANGED_EVENT_TYPE,
            RUN_CREATED_EVENT_TYPE,
            RUN_STATE_CHANGED_EVENT_TYPE,
            MOVE_CREATED_EVENT_TYPE,
            MOVE_STATE_CHANGED_EVENT_TYPE,
        )
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
            meter.enabled(),
            meter.measure("open"),
        ):
            self.start(session, scope, allocated)
        calls = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any("/terminal/runtime_batch.py:" in site for site in call["sites"])
        ]
        self.assertEqual(len(calls), 4)
        self.assertTrue(meter.report()["valid"])
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            job, run = read_job_and_run(session.runtime, allocated.job.id, allocated.run.id)
            move = session.runtime.get_move(allocated.move.id)
            self.assertEqual((run.job_id, move.run_id, move.sequence), (job.id, run.id, 1))
            self.assertEqual((job.state.value, run.state.value, move.state.value), ("running",) * 3)
            self.assertEqual(allocated.job.state.value, "queued")
            self.assertEqual(read_job_and_run(session.runtime, str(uuid4()), run.id), (None, run))
            self.assertEqual(read_job_and_run(session.runtime, job.id, str(uuid4())), (job, None))
            events = [
                event
                for event in session.events.list_events_by_type(event_types=kinds)
                if any(
                    event.payload.get(key) == identity
                    for key, identity in (
                        ("job_id", job.id),
                        ("run_id", run.id),
                        ("move_id", move.id),
                    )
                )
            ]
            self.assertEqual(tuple(event.event_type for event in events), kinds)
            self.assertEqual(
                tuple(event.actor_id for event in events),
                ("fixture.submitter",) * 2 + ("fixture.worker",) * 4,
            )
            self.assertEqual(
                [event.sequence for event in events], sorted({event.sequence for event in events})
            )

    def test_aborted_owner_rolls_back_runtime_rows_and_written_events(self):
        provider, history = self.selected()
        allocated = RuntimeAllocation()
        with (
            self.assertRaisesRegex(RuntimeError, "owner failed"),
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocated)
            raise RuntimeError("owner failed")
        self.assertIsNotNone(allocated.move)
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                read_job_and_run(session.runtime, allocated.job.id, allocated.run.id), (None, None)
            )
            self.assertIsNone(session.runtime.get_move(allocated.move.id))
            self.assertFalse(
                session.events.list_events_for_job_or_run(
                    job_id=allocated.job.id, run_id=allocated.run.id
                )
            )

    def test_terminal_batch_observes_fresh_parents_and_preserves_actor_and_order(self):
        provider, history = self.selected()
        allocation = RuntimeAllocation()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocation)
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            result = session.runtime_commands.finish_single_move(
                scope=scope,
                job_id=allocation.job.id,
                run_id=allocation.run.id,
                move_id=allocation.move.id,
                job_state=JobState.COMPLETED,
                run_state=RunState.COMPLETED,
                move_state=MoveState.COMPLETED,
                job_actor="fixture.submitter",
                run_actor="fixture.worker",
            )
            self.assertIsNot(result, NotImplemented)
            self.assertEqual(tuple(record.state.value for record in result), ("completed",) * 3)
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            rows = session.runtime.single_move_rows(allocation.job.id)
            self.assertEqual((rows.move, rows.run, rows.job), result)
            kinds = (
                MOVE_STATE_CHANGED_EVENT_TYPE,
                RUN_STATE_CHANGED_EVENT_TYPE,
                JOB_STATE_CHANGED_EVENT_TYPE,
            )
            ids = {allocation.move.id, allocation.run.id, allocation.job.id}
            events = [
                event
                for event in session.events.list_events_by_type(event_types=kinds)
                if event.payload["to_state"] == "completed"
                and any(event.payload.get(key) in ids for key in ("move_id", "run_id", "job_id"))
            ]
            self.assertEqual(tuple(e.event_type for e in events), kinds)
            self.assertEqual(
                tuple(e.actor_id for e in events),
                ("fixture.worker", "fixture.worker", "fixture.submitter"),
            )

    def test_ambiguous_run_inventory_keeps_the_individual_read_path(self):
        provider, history = self.selected()
        allocation = RuntimeAllocation()
        with (
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.start(session, scope, allocation)
            session.runtime_commands.create_run_in_current_transaction(
                scope=scope, job_id=allocation.job.id, actor_id="fixture.submitter"
            )
            self.assertIs(session.runtime.single_move_rows(allocation.job.id), NotImplemented)
            missing = session.runtime.single_move_rows(str(uuid4()))
            self.assertEqual((missing.move, missing.run, missing.job), (None, None, None))


class SQLiteInitialMoveTests(InitialMoveContract, unittest.TestCase):
    def provider(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        return sqlite_storage_provider(initialized_home(Path(directory)))

    def test_third_canonical_event_failure_rolls_back_parents_and_earlier_events(self):
        import sqlite3

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        provider, history = self.selected()
        allocation = RuntimeAllocation()
        from contextlib import closing

        with closing(sqlite3.connect(provider.path)) as fixture, fixture:
            fixture.execute(
                "CREATE TRIGGER reject_third_event BEFORE INSERT ON events "
                "WHEN NEW.event_type='kernel.run.created' BEGIN "
                "SELECT RAISE(ABORT,'fixture middle event'); END"
            )
        rejected = False
        with (
            self.assertRaises(ConversationStorageError),
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            try:
                self.start(session, scope, allocation)
            except sqlite3.IntegrityError as exc:
                self.assertIn("fixture middle event", str(exc))
                rejected = True
                raise
        self.assertTrue(rejected)
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            for table in ("jobs", "runs", "moves"):
                self.assertEqual(
                    session._connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
            self.assertFalse(
                session.events.list_events_by_type(event_types=(JOB_CREATED_EVENT_TYPE,))
            )


class PostgreSQLInitialMoveTests(InitialMoveContract, PostgreSQLRestoreFixture):
    def test_compound_savepoint_rolls_back_and_returns_the_same_writer_transport(self):
        provider = self.provider()
        with provider.session() as session, session.transaction():
            lease = session._connection._lease
            native = lease.connection
            with (
                self.assertRaisesRegex(ValueError, "discard fragment"),
                session.transactions.savepoint(),
            ):
                discarded = session.events.append(
                    event_type="fixture.savepoint", actor_id=None, source="fixture", payload={}
                )
                raise ValueError("discard fragment")
            with session.transactions.savepoint():
                kept = session.events.append(
                    event_type="fixture.savepoint", actor_id=None, source="fixture", payload={}
                )
            self.assertFalse(lease.discarded)
        with provider.session() as session, session.transaction():
            self.assertIs(session._connection._lease.connection, native)
            self.assertIsNone(session.events.get_event(discarded.id))
            self.assertEqual(session.events.get_event(kept.id), kept)


class MySQLInitialMoveTests(InitialMoveContract, MySQLRestoreFixture):
    pass


class SQLServerInitialMoveTests(InitialMoveContract, SQLServerRestoreFixture):
    pass


class OracleInitialMoveTests(InitialMoveContract, OracleRestoreFixture):
    pass
