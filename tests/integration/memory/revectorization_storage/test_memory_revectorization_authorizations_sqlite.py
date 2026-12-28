from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from tests.support.memory.revectorization.authorization import NOW, _digest, _parts
from tests.support.substrate.home import sqlite_schema_home

LATER = "2026-07-18T08:00:01Z"
LATEST = "2026-07-18T08:00:02Z"


def _create_job_authorization(
    connection: sqlite3.Connection,
    *,
    provider_id: str = "fixture.memory.revectorize",
    provider_plugin_id: str = "ai.branespace.memory.fixture",
    memory_scope_id: str = "agent.memory.scope.personal.v1",
    memory_scope_digest: str = _digest("3"),
) -> tuple[MemoryRevectorizeJobMetadata, MemoryRevectorizeJobAuthorization]:
    parts = _parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
        memory_scope_digest=memory_scope_digest,
    )
    job = SQLiteRuntimeStore(connection).create_job(
        job_type=MEMORY_REVECTORIZE_JOB_TYPE,
        payload=parts.metadata.payload,
    )
    authorization = parts.authorization(job_id=job.id)
    return parts.metadata, authorization


def _upsert_plugin_settings(
    connection: sqlite3.Connection,
    *,
    plugin_id: str,
    revision: str,
) -> None:
    SQLitePluginSettingsStore(connection).upsert(
        plugin_id=plugin_id,
        plugin_version="1.0.0",
        manifest_digest=_digest("1"),
        revision=revision,
        settings={},
    )


class MemoryRevectorizationAuthorizationSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.home = sqlite_schema_home(root)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteMemoryRevectorizeJobAuthorizationStore(self.connection)

    def _active_authorization(self) -> MemoryRevectorizeJobAuthorization:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
        return authorization

    def test_acquisition_generation_fences_stale_contexts(self) -> None:
        authorization = self._active_authorization()

        first = self.store.acquire(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            now=LATER,
        )
        second = self.store.acquire(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            now=LATEST,
        )

        self.assertEqual(first.acquisition_generation, 1)
        self.assertEqual(first.last_acquired_at, LATER)
        self.assertEqual(second.acquisition_generation, 2)
        self.assertEqual(second.last_acquired_at, LATEST)
        same_timestamp = self.store.acquire(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            now=LATEST,
        )
        self.assertEqual(same_timestamp.acquisition_generation, 3)
        provider_plugin_id = authorization.payload["provider"]["provider_plugin_id"]
        _upsert_plugin_settings(
            self.connection,
            plugin_id=provider_plugin_id,
            revision=authorization.payload["desired_settings_revision"],
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "requires reserve_cutover",
        ):
            self.store.transition(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=3,
                state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                now=LATEST,
            )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "settings or lifecycle fence",
        ):
            self.store.reserve_cutover(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=2,
                now=LATEST,
            )
        cutover = self.store.reserve_cutover(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_acquisition_generation=3,
            now=LATEST,
        )
        self.assertIs(cutover.state, MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED)
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.store.acquire(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=LATEST,
            )
        reconciliation = self.store.acquire(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
            now=LATEST,
        )
        self.assertEqual(reconciliation.acquisition_generation, 4)
        self.assertIs(
            reconciliation.state,
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
        )

    def test_concurrent_connections_receive_distinct_atomic_acquisition_generations(self) -> None:
        authorization = self._active_authorization()
        barrier = Barrier(2)

        def acquire_on_own_connection(now: str) -> tuple[int, tuple[str, ...]]:
            with closing(connect_database(database_path(self.home))) as connection:
                statements: list[str] = []
                connection.set_trace_callback(statements.append)
                barrier.wait()
                record = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).acquire(
                    job_id=authorization.job_id,
                    authorization_digest=authorization.digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    now=now,
                )
                return record.acquisition_generation, tuple(statements)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(
                executor.map(
                    acquire_on_own_connection,
                    (LATER, LATEST),
                )
            )

        self.assertEqual({generation for generation, _ in results}, {1, 2})
        for _, statements in results:
            authority_statements = tuple(
                statement
                for statement in statements
                if "memory_revectorization_job_authorizations" in statement
            )
            self.assertTrue(authority_statements)
            self.assertTrue(
                any(
                    "RETURNING" in statement and statement.lstrip().startswith("UPDATE")
                    for statement in authority_statements
                )
            )
            self.assertFalse(
                any(statement.lstrip().startswith("SELECT") for statement in authority_statements)
            )

    def test_cancellation_and_cutover_have_one_winner_then_invalidate(self) -> None:
        authorization = self._active_authorization()
        cancelled = self.store.transition(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
            now=LATER,
        )
        self.assertEqual(cancelled.cancel_requested_at, LATER)
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.store.acquire(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=LATEST,
            )
        reconciliation = self.store.acquire(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
            now=LATEST,
        )
        self.assertEqual(reconciliation.acquisition_generation, 1)
        self.assertIs(
            reconciliation.state,
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.store.transition(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                now=LATEST,
            )
        invalidated = self.store.transition(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
            expected_acquisition_generation=1,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=LATEST,
        )
        self.assertEqual(invalidated.cancel_requested_at, LATER)
        self.assertEqual(invalidated.invalidated_at, LATEST)
        with self.assertRaises(MemoryRevectorizationValidationError):
            self.store.acquire(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=LATEST,
            )


if __name__ == "__main__":
    unittest.main()
