from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations.store import (
    MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT,
    MemoryRevectorizeLiveJobAuthorizationRecord,
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.memory.revectorization.authorization import NOW, _digest, _parts


class MemoryRevectorizationLiveScanTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name) / ".branespace"
        ensure_home(self.home)
        initialize_database(self.home)

    def test_ordering_limit_and_exact_closed_records(self) -> None:
        jobs = tuple(self._create_live_job(index=index)[0] for index in range(4))
        created_at = {
            jobs[0].id: "2026-07-18T10:00:03.000Z",
            jobs[1].id: "2026-07-18T10:00:01.000Z",
            jobs[2].id: "2026-07-18T10:00:01.000Z",
            jobs[3].id: "2026-07-18T10:00:02.000Z",
        }
        with closing(connect_existing_database(database_path(self.home))) as connection:
            for job_id, timestamp in created_at.items():
                connection.execute(
                    "UPDATE jobs SET created_at = ? WHERE id = ?",
                    (timestamp, job_id),
                )

            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            all_records = store.list_live(limit=MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT)
            limited = store.list_live(limit=2)

        expected_ids = tuple(
            sorted((job.id for job in jobs), key=lambda job_id: (created_at[job_id], job_id))
        )
        self.assertIs(type(all_records), tuple)
        self.assertEqual(tuple(record.job.id for record in all_records), expected_ids)
        self.assertEqual(tuple(record.job.id for record in limited), expected_ids[:2])
        for record in all_records:
            with self.subTest(job_id=record.job.id):
                self.assertIs(type(record), MemoryRevectorizeLiveJobAuthorizationRecord)
                self.assertIs(type(record.job), Job)
                self.assertEqual(record.metadata.payload, record.job.payload)
                self.assertEqual(record.authorization_record.job_id, record.job.id)
                self.assertNotIn(record.job.id, repr(record))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            for invalid_limit in (
                0,
                -1,
                True,
                1.0,
                MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT + 1,
            ):
                with (
                    self.subTest(invalid_limit=invalid_limit),
                    self.assertRaises(MemoryRevectorizationValidationError),
                ):
                    store.list_live(limit=invalid_limit)  # type: ignore[arg-type]

    def test_live_state_matrix_excludes_terminal_invalidated_and_unrelated_jobs(self) -> None:
        active_queued, _ = self._create_live_job(index=1)
        active_running, _ = self._create_live_job(index=2, job_state=JobState.RUNNING)
        cancel_queued, cancel_authorization = self._create_live_job(index=3)
        cutover_running, cutover_authorization = self._create_live_job(
            index=4,
            job_state=JobState.RUNNING,
        )
        terminal_jobs = tuple(
            self._create_terminal_job(index=index, state=state)
            for index, state in enumerate(
                (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED),
                start=5,
            )
        )

        with closing(connect_existing_database(database_path(self.home))) as connection:
            authorization_store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            authorization_store.transition(
                job_id=cancel_queued.id,
                authorization_digest=cancel_authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )
            parts = _parts(
                memory_scope_id="agent.memory.scope.scan_4.v1",
                memory_scope_digest=_scope_digest(4),
            )
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id=parts.binding.provider_plugin_id,
                plugin_version="1.0.0",
                manifest_digest=parts.binding.payload["provider"]["activated_manifest_digest"],
                revision=parts.binding.payload["desired_settings_revision"],
                settings={},
            )
            authorization_store.reserve_cutover(
                job_id=cutover_running.id,
                authorization_digest=cutover_authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )
            unrelated = SQLiteRuntimeStore(connection).create_job(
                job_type="fixture.other.job",
                payload={},
            )

            records = authorization_store.list_live(
                limit=MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT
            )

        by_id = {record.job.id: record for record in records}
        self.assertEqual(
            set(by_id),
            {active_queued.id, active_running.id, cancel_queued.id, cutover_running.id},
        )
        self.assertIs(by_id[active_queued.id].job.state, JobState.QUEUED)
        self.assertIs(by_id[active_running.id].job.state, JobState.RUNNING)
        self.assertIs(
            by_id[cancel_queued.id].authorization_record.state,
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )
        self.assertIs(
            by_id[cutover_running.id].authorization_record.state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )
        excluded_ids = {
            unrelated.id,
            *(job.id for job in terminal_jobs),
        }
        self.assertTrue(excluded_ids.isdisjoint(by_id))

    def test_live_job_requires_one_exact_live_authorization_in_the_bounded_page(self) -> None:
        parts = _parts(
            memory_scope_id="agent.memory.scope.scan_orphan.v1",
            memory_scope_digest=_digest("e"),
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            runtime_store = SQLiteRuntimeStore(connection)
            authorization_store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            orphan = runtime_store.create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                payload=parts.metadata.payload,
            )
            with self.assertRaises(MemoryRevectorizationValidationError):
                authorization_store.list_live(limit=1)

            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=orphan.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            authorization_store.create(authorization=authorization, now=NOW)
            authorization_store.transition(
                job_id=orphan.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
            with self.assertRaises(MemoryRevectorizationValidationError):
                authorization_store.list_live(limit=1)

            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=runtime_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                runtime_service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=orphan.id,
                    state=JobState.CANCELLED,
                    actor_id=None,
                )
            self.assertEqual(authorization_store.list_live(limit=1), ())

    def test_mismatched_and_corrupt_evidence_fail_closed(self) -> None:
        job, authorization = self._create_live_job(index=1)
        original_payload = dict(job.payload)
        mismatch = _parts(
            memory_scope_id="agent.memory.scope.scan.mismatch.v1",
            memory_scope_digest=_digest("d"),
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_identity_guard"
            )
            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (encode_canonical_json(dict(mismatch.metadata.payload)), job.id),
            )
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            with self.assertRaisesRegex(
                MemoryRevectorizationValidationError,
                "do not match",
            ):
                store.list_live(limit=1)

            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (encode_canonical_json(original_payload), job.id),
            )
            connection.execute(
                "DROP TRIGGER memory_revectorization_job_authorizations_identity_immutable"
            )
            connection.execute(
                """
                UPDATE memory_revectorization_job_authorizations
                SET authorization_digest = ?
                WHERE job_id = ?
                """,
                (_digest("f"), job.id),
            )
            with self.assertRaisesRegex(
                MemoryRevectorizationValidationError,
                "identity is inconsistent",
            ):
                store.list_live(limit=1)

            connection.execute(
                """
                UPDATE memory_revectorization_job_authorizations
                SET authorization_digest = ?
                WHERE job_id = ?
                """,
                (authorization.digest, job.id),
            )
            duplicate_store = SQLiteMemoryRevectorizeJobAuthorizationStore(
                _DuplicateRowsConnection(connection)
            )
            with self.assertRaisesRegex(
                MemoryRevectorizationValidationError,
                "duplicate or unordered",
            ):
                duplicate_store.list_live(limit=2)

    def _create_live_job(
        self,
        *,
        index: int,
        job_state: JobState = JobState.QUEUED,
    ) -> tuple[Job, MemoryRevectorizeJobAuthorization]:
        parts = _parts(
            memory_scope_id=f"agent.memory.scope.scan_{index}.v1",
            memory_scope_digest=_scope_digest(index),
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                job = runtime_service.create_job_in_current_transaction(
                    scope=scope,
                    job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                    payload=parts.metadata.payload,
                    actor_id=None,
                )
                authorization = MemoryRevectorizeJobAuthorization.from_parts(
                    job_id=job.id,
                    job_metadata=parts.metadata,
                    binding=parts.binding,
                    authority_scope=parts.scope,
                )
                SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                    authorization=authorization,
                    now=NOW,
                )
                if job_state is JobState.RUNNING:
                    job = runtime_service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=None,
                    )
                elif job_state is not JobState.QUEUED:
                    raise ValueError("live Job state must be queued or running")
        return job, authorization

    def _create_terminal_job(self, *, index: int, state: JobState) -> Job:
        job, authorization = self._create_live_job(index=index)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                    job_id=job.id,
                    authorization_digest=authorization.digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=0,
                    state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                    now=NOW,
                )
                if state is not JobState.CANCELLED:
                    runtime_service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=None,
                    )
                job = runtime_service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=state,
                    actor_id=None,
                )
        return job


class _DuplicateRowsCursor:
    def __init__(self, rows: tuple[sqlite3.Row, ...]) -> None:
        self._rows = rows

    def fetchall(self) -> list[sqlite3.Row]:
        return list(self._rows + self._rows[:1])


class _DuplicateRowsConnection:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def execute(self, statement: str, parameters: tuple[object, ...]) -> _DuplicateRowsCursor:
        rows = tuple(self._connection.execute(statement, parameters).fetchall())
        return _DuplicateRowsCursor(rows)


def _scope_digest(index: int) -> str:
    return _digest(format(index % 16, "x"))


if __name__ == "__main__":
    unittest.main()
