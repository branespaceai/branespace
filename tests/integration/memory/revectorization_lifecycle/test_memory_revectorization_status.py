from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.operator.queries as status_queries
from branespace.app.services.memory.revectorizations.operator.dtos import (
    MemoryRevectorizationStatusResult,
)
from branespace.app.services.memory.revectorizations.operator.queries import (
    get_memory_revectorization_status,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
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
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.memory.revectorization.acquisition import NOW, _digest, _Parts, _parts

MISSING_JOB_ID = "123e4567-e89b-42d3-a456-426614174000"


class MemoryRevectorizationStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name) / ".branespace"
        ensure_home(self.home)
        initialize_database(self.home)

    def test_found_projection_is_exact_content_free_and_read_only(self) -> None:
        parts, job, authorization = self._create_job_authorization(self.home)
        path = database_path(self.home)
        before_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        before_counts = self._durable_counts(self.home)

        with patch.object(
            status_queries,
            "resolve_activated_connection_type",
            side_effect=AssertionError("status must not resolve or invoke a plugin"),
        ):
            result = self._status(self.home, job.id)

        self.assertEqual(result.result_state, "found")
        self.assertEqual(result.job_id, job.id)
        self.assertEqual(result.job_type, MEMORY_REVECTORIZE_JOB_TYPE)
        self.assertEqual(result.job_state, "queued")
        self.assertEqual(result.memory_provider_id, parts.binding.provider_id)
        self.assertEqual(
            result.memory_provider_plugin_id,
            parts.binding.provider_plugin_id,
        )
        self.assertEqual(
            result.memory_scope_id,
            parts.metadata.payload["memory_scope"]["memory_scope_id"],
        )
        self.assertEqual(
            result.desired_settings_revision,
            parts.metadata.payload["desired_settings_revision"],
        )
        self.assertEqual(
            result.target_embedding_provider_id,
            parts.metadata.payload["target_embedding"]["provider"]["provider_id"],
        )
        self.assertEqual(
            result.target_embedding_model_id,
            parts.metadata.payload["target_embedding"]["model"]["model_id"],
        )
        self.assertEqual(
            result.target_vector_space_digest,
            parts.metadata.payload["target_embedding"]["vector_space"]["digest"],
        )
        self.assertEqual(result.authorization_state, "active")
        self.assertEqual(result.created_at, job.created_at)
        self.assertEqual(result.updated_at, job.updated_at)

        projection = asdict(result)
        self.assertEqual(
            frozenset(projection),
            frozenset(
                (
                    "result_state",
                    "result_reason",
                    "job_id",
                    "job_type",
                    "job_state",
                    "memory_provider_id",
                    "memory_provider_plugin_id",
                    "memory_scope_id",
                    "desired_settings_revision",
                    "target_embedding_provider_id",
                    "target_embedding_model_id",
                    "target_vector_space_digest",
                    "authorization_state",
                    "created_at",
                    "updated_at",
                )
            ),
        )
        rendered = repr(projection)
        for forbidden in (
            parts.metadata.payload["idempotency_request_digest"],
            parts.metadata.payload["binding"]["digest"],
            parts.metadata.payload["authority_scope"]["digest"],
            parts.metadata.payload["source"]["embedding_provider_id"],
            parts.metadata.payload["source"]["embedding_model_id"],
            parts.metadata.payload["source"]["vector_space_digest"],
            authorization.digest,
        ):
            self.assertNotIn(forbidden, rendered)
        self.assertNotIn(job.id, repr(result))
        self.assertEqual(self._durable_counts(self.home), before_counts)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before_hash)

    def test_closed_job_and_authorization_state_matrix(self) -> None:
        for job_state in (JobState.QUEUED, JobState.RUNNING):
            for authorization_state in (
                MemoryRevectorizeJobAuthorizationState.ACTIVE,
                MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
            ):
                with self.subTest(
                    job_state=job_state.value,
                    authorization_state=authorization_state.value,
                ):
                    home = self._fresh_home()
                    _, job, authorization = self._create_job_authorization(home)
                    self._make_live_state(
                        home,
                        job=job,
                        authorization=authorization,
                        job_state=job_state,
                        authorization_state=authorization_state,
                    )
                    result = self._status(home, job.id)
                    self.assertEqual(result.result_state, "found")
                    self.assertEqual(result.job_state, job_state.value)
                    self.assertEqual(
                        result.authorization_state,
                        authorization_state.value,
                    )

        for terminal_state in (
            JobState.COMPLETED,
            JobState.FAILED,
            JobState.CANCELLED,
        ):
            with self.subTest(terminal_state=terminal_state.value):
                home = self._fresh_home()
                _, job, authorization = self._create_job_authorization(home)
                self._make_terminal_state(
                    home,
                    job=job,
                    authorization=authorization,
                    terminal_state=terminal_state,
                )
                result = self._status(home, job.id)
                self.assertEqual(result.result_state, "found")
                self.assertEqual(result.job_state, terminal_state.value)
                self.assertEqual(result.authorization_state, "invalidated")

    def test_missing_wrong_type_and_invalid_inputs_are_closed(self) -> None:
        missing = self._status(self.home, MISSING_JOB_ID)
        malformed = self._status(self.home, "not-a-job-id")
        noncanonical = self._status(self.home, MISSING_JOB_ID.upper())
        invalid_home = get_memory_revectorization_status(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            app_home="not-a-path",  # type: ignore[arg-type]
            job_id=MISSING_JOB_ID,
        )
        unavailable_home = self._fresh_path_without_database()
        unavailable = self._status(unavailable_home, MISSING_JOB_ID)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            wrong_type = SQLiteRuntimeStore(connection).create_job(
                job_type="fixture.other.job",
                payload={"private": "must-not-be-read-as-Memory"},
            )
        wrong_type_result = self._status(self.home, wrong_type.id)

        self.assertEqual(missing.result_state, "not_found")
        self.assertEqual(missing.job_id, MISSING_JOB_ID)
        self.assertEqual(wrong_type_result.result_state, "not_found")
        self.assertEqual(wrong_type_result.job_id, wrong_type.id)
        for result in (malformed, noncanonical, invalid_home):
            self.assertEqual(result.result_state, "input_invalid")
            self.assertIsNone(result.job_id)
        self.assertEqual(unavailable.result_state, "unavailable")
        self.assertEqual(unavailable.job_id, MISSING_JOB_ID)

    def test_missing_corrupt_mismatched_or_impossible_evidence_is_unavailable(self) -> None:
        cases: list[tuple[str, Path, str]] = []

        missing_home = self._fresh_home()
        _, missing_job, _ = self._create_job_authorization(
            missing_home,
            create_authorization=False,
        )
        cases.append(("missing authorization", missing_home, missing_job.id))

        metadata_home = self._fresh_home()
        _, metadata_job, _ = self._create_job_authorization(metadata_home)
        mismatched_metadata = _parts(source_vector_space_digest=_digest("a")).metadata
        with closing(connect_existing_database(database_path(metadata_home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_identity_guard"
            )
            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (
                    encode_canonical_json(dict(mismatched_metadata.payload)),
                    metadata_job.id,
                ),
            )
        cases.append(("metadata mismatch", metadata_home, metadata_job.id))

        authorization_home = self._fresh_home()
        _, authorization_job, _ = self._create_job_authorization(authorization_home)
        with closing(connect_existing_database(database_path(authorization_home))) as connection:
            connection.execute(
                "DROP TRIGGER memory_revectorization_job_authorizations_identity_immutable"
            )
            connection.execute(
                """
                UPDATE memory_revectorization_job_authorizations
                SET authorization_digest = ?
                WHERE job_id = ?
                """,
                (_digest("b"), authorization_job.id),
            )
        cases.append(("authorization corruption", authorization_home, authorization_job.id))

        invalidated_home = self._fresh_home()
        _, invalidated_job, invalidated_authorization = self._create_job_authorization(
            invalidated_home
        )
        with closing(connect_existing_database(database_path(invalidated_home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=invalidated_job.id,
                authorization_digest=invalidated_authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
        cases.append(("invalidated live Job", invalidated_home, invalidated_job.id))

        terminal_home = self._fresh_home()
        _, terminal_job, _ = self._create_job_authorization(terminal_home)
        with closing(connect_existing_database(database_path(terminal_home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_terminal_guard"
            )
            connection.execute(
                "UPDATE jobs SET state = 'completed' WHERE id = ?",
                (terminal_job.id,),
            )
        cases.append(("terminal Job with live authority", terminal_home, terminal_job.id))

        for label, home, job_id in cases:
            with self.subTest(label=label):
                result = self._status(home, job_id)
                self.assertEqual(result.result_state, "unavailable")
                self.assertEqual(result.job_id, job_id)
                self.assertIsNone(result.job_type)
                self.assertIsNone(result.job_state)
                self.assertIsNone(result.authorization_state)

    def test_status_dto_rejects_partial_or_diagnostic_projection_shapes(self) -> None:
        with self.assertRaisesRegex(ValueError, "complete projection"):
            MemoryRevectorizationStatusResult(
                result_state="found",
                result_reason="Memory revectorization status found.",
                job_id=MISSING_JOB_ID,
            )
        with self.assertRaisesRegex(ValueError, "cannot expose"):
            MemoryRevectorizationStatusResult(
                result_state="unavailable",
                result_reason="Memory revectorization status is unavailable.",
                job_id=MISSING_JOB_ID,
                job_type=MEMORY_REVECTORIZE_JOB_TYPE,
            )
        with self.assertRaisesRegex(ValueError, "does not match"):
            MemoryRevectorizationStatusResult(
                result_state="not_found",
                result_reason="raw sqlite diagnostic",
                job_id=MISSING_JOB_ID,
            )

    def _create_job_authorization(
        self,
        home: Path,
        *,
        create_authorization: bool = True,
    ) -> tuple[_Parts, Job, MemoryRevectorizeJobAuthorization]:
        parts = _parts()
        with closing(connect_existing_database(database_path(home))) as connection:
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
                if create_authorization:
                    SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                        authorization=authorization,
                        now=NOW,
                    )
        return parts, job, authorization

    def _make_live_state(
        self,
        home: Path,
        *,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
        job_state: JobState,
        authorization_state: MemoryRevectorizeJobAuthorizationState,
    ) -> None:
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            if job_state is JobState.RUNNING:
                runtime_service.transition_job(
                    job_id=job.id,
                    state=JobState.RUNNING,
                    actor_id=None,
                )
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            if authorization_state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                return
            if authorization_state is MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED:
                store.transition(
                    job_id=job.id,
                    authorization_digest=authorization.digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=0,
                    state=authorization_state,
                    now=NOW,
                )
                return
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id="ai.branespace.memory.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                revision="settings-revision-7",
                settings={},
            )
            store.reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )

    def _make_terminal_state(
        self,
        home: Path,
        *,
        job: Job,
        authorization: MemoryRevectorizeJobAuthorization,
        terminal_state: JobState,
    ) -> None:
        with closing(connect_existing_database(database_path(home))) as connection:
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
                if terminal_state is not JobState.CANCELLED:
                    runtime_service.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=None,
                    )
                runtime_service.transition_job_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    state=terminal_state,
                    actor_id=None,
                )

    def _fresh_home(self) -> Path:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        home = Path(temporary_directory.name) / ".branespace"
        ensure_home(home)
        initialize_database(home)
        return home

    def _fresh_path_without_database(self) -> Path:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        return Path(temporary_directory.name) / ".branespace"

    @staticmethod
    def _status(home: Path, job_id: str) -> MemoryRevectorizationStatusResult:
        return get_memory_revectorization_status(
            storage_provider=SQLiteConversationStorageProvider(database_path(home)),
            app_home=home,
            job_id=job_id,
        )

    @staticmethod
    def _durable_counts(home: Path) -> tuple[int, ...]:
        with closing(connect_existing_database(database_path(home))) as connection:
            return tuple(
                int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in (
                    "events",
                    "jobs",
                    "runs",
                    "moves",
                    "command_idempotency",
                    "memory_revectorization_job_authorizations",
                )
            )


if __name__ == "__main__":
    unittest.main()
