from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    RuntimeValidationError,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService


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
