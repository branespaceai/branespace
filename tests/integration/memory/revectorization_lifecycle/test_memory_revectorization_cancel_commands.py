from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.operator.cancel as cancel_commands
from branespace.app.services.memory.revectorizations.operator.cancel import (
    MEMORY_REVECTORIZATION_CANCEL_COMMAND,
    _cancel_memory_revectorization_from_local_http,
    cancel_memory_revectorization_from_local_operator,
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
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.memory.revectorization.acquisition import NOW, _digest, _Parts, _parts

HTTP_AUTHORITY_SCOPE = "fixture.local.http.verified-authority.v1"
HTTP_IDEMPOTENCY_KEY = "fixture-memory-revectorization-cancel"


class MemoryRevectorizationCancelCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name) / ".branespace"
        ensure_home(self.home)
        initialize_database(self.home)

    def test_cli_cancels_at_exact_acquisition_generation_without_side_effects(self) -> None:
        parts, job, authorization = self._create_job_authorization()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            first = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=NOW,
            )
            acquired = store.acquire(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=NOW,
            )
        self.assertEqual(first.acquisition_generation, 1)
        self.assertEqual(acquired.acquisition_generation, 2)
        before = self._core_counts()

        result = cancel_memory_revectorization_from_local_operator(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            home=self.home,
            job_id=job.id,
            actor_id="fixture.local.operator",
        )

        self.assertEqual(result.result_state, "cancel_requested")
        self.assertEqual(result.job_id, job.id)
        self.assertEqual(result.job_state, "queued")
        self.assertEqual(result.authorization_state, "cancel_requested")
        self.assertEqual(result.requested_provider_id, parts.binding.provider_id)
        self.assertIsNone(result.idempotency_state)
        self.assertEqual(self._core_counts(), before)
        record = self._authorization(job.id)
        self.assertIs(record.state, MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED)
        self.assertEqual(record.acquisition_generation, 2)
        self.assertNotIn(job.id, repr(result))
        self.assertNotIn(parts.binding.provider_id, repr(result))

    def test_cli_repeat_recognizes_existing_request_without_registry_state(self) -> None:
        _, job, _ = self._create_job_authorization()

        first = self._cli_cancel(job.id)
        persisted_after_first = self._authorization(job.id)
        second = self._cli_cancel(job.id)
        persisted_after_second = self._authorization(job.id)

        self.assertEqual(first.result_state, "cancel_requested")
        self.assertEqual(second.result_state, "already_requested")
        self.assertEqual(
            persisted_after_second.cancel_requested_at,
            persisted_after_first.cancel_requested_at,
        )
        self.assertEqual(self._table_count("command_idempotency"), 0)

    def test_http_replay_and_conflict_never_reapply_cancel_transition(self) -> None:
        _, first_job, _ = self._create_job_authorization()
        _, second_job, _ = self._create_job_authorization(
            parts=_parts_for_memory_scope(
                memory_scope_id="agent.memory.scope.other.v1",
                memory_scope_digest=_digest("b"),
            )
        )

        first = self._http_cancel(first_job.id)
        with patch.object(
            cancel_commands,
            "_apply_cancel_state",
            side_effect=AssertionError("an idempotency replay must not apply the command"),
        ):
            replay = self._http_cancel(first_job.id)
            conflict = self._http_cancel(second_job.id)

        self.assertEqual(first.result_state, "cancel_requested")
        self.assertEqual(first.idempotency_state, "reserved")
        self.assertEqual(first.idempotency_record_state, "completed")
        self.assertEqual(replay.result_state, "duplicate_completed")
        self.assertEqual(replay.job_id, first_job.id)
        self.assertEqual(replay.idempotency_record_state, "completed")
        self.assertEqual(conflict.result_state, "idempotency_conflict")
        self.assertIsNone(conflict.job_id)
        self.assertIs(
            self._authorization(second_job.id).state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )
        self.assertEqual(self._table_count("command_idempotency"), 1)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            row = connection.execute(
                """
                SELECT command_name, command_origin, authority_scope, caller_plugin_id,
                       capability_name, requested_provider_id, invocation_id, state
                FROM command_idempotency
                """
            ).fetchone()
        assert row is not None
        self.assertEqual(row["command_name"], MEMORY_REVECTORIZATION_CANCEL_COMMAND)
        self.assertEqual(row["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(row["authority_scope"], HTTP_AUTHORITY_SCOPE)
        self.assertEqual(row["caller_plugin_id"], "")
        self.assertEqual(row["capability_name"], MEMORY_REVECTORIZE_CAPABILITY_NAME)
        self.assertEqual(row["requested_provider_id"], _parts().binding.provider_id)
        self.assertEqual(row["invocation_id"], first_job.id)
        self.assertEqual(row["state"], "completed")

    def test_http_completion_failure_rolls_back_reservation_and_cancel_cas(self) -> None:
        _, job, _ = self._create_job_authorization()
        before = self._core_counts()

        with patch.object(
            cancel_commands,
            "_complete_http_idempotency",
            side_effect=RuntimeError("injected completion failure"),
        ):
            result = self._http_cancel(job.id)

        self.assertEqual(result.result_state, "unavailable")
        self.assertEqual(self._core_counts(), before)
        self.assertIs(
            self._authorization(job.id).state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )

    def test_cutover_wins_and_cancel_never_changes_job_or_authorization(self) -> None:
        parts, job, authorization = self._create_job_authorization()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id=parts.binding.provider_plugin_id,
                plugin_version="1.0.0",
                manifest_digest=parts.binding.payload["provider"]["activated_manifest_digest"],
                revision=parts.binding.payload["desired_settings_revision"],
                settings={},
            )
            reserved = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).reserve_cutover(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=NOW,
            )
        before = self._core_counts()

        result = self._cli_cancel(job.id)

        self.assertEqual(result.result_state, "cutover_won")
        self.assertEqual(result.result_reason, cancel_commands.CUTOVER_WON_REASON)
        self.assertEqual(result.job_state, "queued")
        self.assertEqual(result.authorization_state, "cutover_reserved")
        self.assertEqual(self._authorization(job.id), reserved)
        self.assertEqual(self._core_counts(), before)

    def test_all_terminal_job_states_are_recognized_only_with_invalidated_authority(
        self,
    ) -> None:
        for terminal_state in (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED):
            with self.subTest(terminal_state=terminal_state.value):
                _, job, authorization = self._create_job_authorization()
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
                before = self._core_counts()

                result = self._cli_cancel(job.id)

                self.assertEqual(result.result_state, "already_terminal")
                self.assertEqual(result.job_state, terminal_state.value)
                self.assertEqual(result.authorization_state, "invalidated")
                self.assertEqual(self._core_counts(), before)

    def test_missing_wrong_type_missing_authority_and_invalidated_nonterminal_fail_closed(
        self,
    ) -> None:
        missing = self._cli_cancel("123e4567-e89b-42d3-a456-426614174000")
        malformed = self._cli_cancel("not-a-job-id")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            wrong_type = SQLiteRuntimeStore(connection).create_job(
                job_type="fixture.other.job",
                payload={},
            )
        wrong_type_result = self._cli_cancel(wrong_type.id)
        _, no_authority_job, _ = self._create_job_authorization(create_authorization=False)
        no_authority = self._cli_cancel(no_authority_job.id)
        _, invalidated_job, invalidated_authorization = self._create_job_authorization()
        assert invalidated_authorization is not None
        with closing(connect_existing_database(database_path(self.home))) as connection:
            SQLiteMemoryRevectorizeJobAuthorizationStore(connection).transition(
                job_id=invalidated_job.id,
                authorization_digest=invalidated_authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now=NOW,
            )
        invalidated_nonterminal = self._cli_cancel(invalidated_job.id)

        self.assertEqual(malformed.result_state, "input_invalid")
        for result in (missing, wrong_type_result, no_authority, invalidated_nonterminal):
            with self.subTest(result=result.result_state):
                self.assertEqual(result.result_state, "unavailable")
                self.assertIsNone(result.job_id)
                self.assertIsNone(result.authorization_state)
        self.assertIs(
            self._authorization(invalidated_job.id).state,
            MemoryRevectorizeJobAuthorizationState.INVALIDATED,
        )

    def test_valid_but_mismatched_metadata_fails_closed_without_mutation(self) -> None:
        _, job, _ = self._create_job_authorization()
        mismatched = _parts(source_vector_space_digest=_digest("a"))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DROP TRIGGER jobs_memory_revectorization_authorization_identity_guard"
            )
            connection.execute(
                "UPDATE jobs SET payload_json = ? WHERE id = ?",
                (encode_canonical_json(dict(mismatched.metadata.payload)), job.id),
            )

        result = self._cli_cancel(job.id)

        self.assertEqual(result.result_state, "unavailable")
        record = self._authorization(job.id)
        self.assertIs(record.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)
        self.assertEqual(record.acquisition_generation, 0)

    def test_commit_outcome_unknown_is_distinct_and_claims_no_persisted_state(self) -> None:
        _, job, _ = self._create_job_authorization()
        original_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def transaction_with_unknown_commit(self: SQLiteUnitOfWork):
            with original_transaction(self) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("injected uncertainty")

        with patch.object(
            SQLiteUnitOfWork,
            "transaction",
            transaction_with_unknown_commit,
        ):
            result = self._cli_cancel(job.id)

        self.assertEqual(result.result_state, "outcome_unknown")
        self.assertIsNone(result.job_id)
        self.assertIsNone(result.authorization_state)
        self.assertIs(
            self._authorization(job.id).state,
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        )

    def test_invalid_http_authority_or_key_creates_no_command_state(self) -> None:
        _, job, _ = self._create_job_authorization()
        bad_scope = _cancel_memory_revectorization_from_local_http(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            home=self.home,
            job_id=job.id,
            verified_authority_scope=" padded ",
            idempotency_key=HTTP_IDEMPOTENCY_KEY,
        )
        bad_key = _cancel_memory_revectorization_from_local_http(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            home=self.home,
            job_id=job.id,
            verified_authority_scope=HTTP_AUTHORITY_SCOPE,
            idempotency_key=" padded ",
        )

        self.assertEqual(bad_scope.result_state, "input_invalid")
        self.assertEqual(bad_key.result_state, "input_invalid")
        self.assertEqual(self._table_count("command_idempotency"), 0)
        self.assertIs(
            self._authorization(job.id).state,
            MemoryRevectorizeJobAuthorizationState.ACTIVE,
        )

    def _create_job_authorization(
        self,
        *,
        parts: _Parts | None = None,
        create_authorization: bool = True,
    ) -> tuple[_Parts, Job, MemoryRevectorizeJobAuthorization | None]:
        exact_parts = _parts() if parts is None else parts
        authorization: MemoryRevectorizeJobAuthorization | None = None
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
                    payload=exact_parts.metadata.payload,
                    actor_id=None,
                )
                if create_authorization:
                    authorization = MemoryRevectorizeJobAuthorization.from_parts(
                        job_id=job.id,
                        job_metadata=exact_parts.metadata,
                        binding=exact_parts.binding,
                        authority_scope=exact_parts.scope,
                    )
                    SQLiteMemoryRevectorizeJobAuthorizationStore(connection).create(
                        authorization=authorization,
                        now=NOW,
                    )
        return exact_parts, job, authorization

    def _cli_cancel(self, job_id: str):
        return cancel_memory_revectorization_from_local_operator(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            home=self.home,
            job_id=job_id,
        )

    def _http_cancel(self, job_id: str):
        return _cancel_memory_revectorization_from_local_http(
            storage_provider=SQLiteConversationStorageProvider(database_path(self.home)),
            home=self.home,
            job_id=job_id,
            verified_authority_scope=HTTP_AUTHORITY_SCOPE,
            idempotency_key=HTTP_IDEMPOTENCY_KEY,
        )

    def _authorization(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            record = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(job_id)
        assert record is not None
        return record

    def _table_count(self, table_name: str) -> int:
        if table_name not in {"command_idempotency", "events", "jobs", "moves", "runs"}:
            raise ValueError("unsupported table")
        with closing(connect_existing_database(database_path(self.home))) as connection:
            row = connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
        assert row is not None
        return int(row[0])

    def _core_counts(self) -> tuple[int, int, int, int]:
        return (
            self._table_count("events"),
            self._table_count("runs"),
            self._table_count("moves"),
            self._table_count("command_idempotency"),
        )


def _parts_for_memory_scope(
    *,
    memory_scope_id: str,
    memory_scope_digest: str,
) -> _Parts:
    base = _parts()
    payload = base.binding.payload
    target = payload["target_embedding"]
    binding = MemoryRevectorizeBinding.from_parts(
        provider_id=payload["provider"]["provider_id"],
        provider_plugin_id=payload["provider"]["provider_plugin_id"],
        provider_activated_manifest_digest=payload["provider"]["activated_manifest_digest"],
        provider_runtime_artifact_revision=payload["provider"]["runtime_artifact_revision"],
        memory_scope_id=memory_scope_id,
        memory_scope_digest=memory_scope_digest,
        source_embedding_provider_id=payload["source"]["embedding_provider_id"],
        source_embedding_model_id=payload["source"]["embedding_model_id"],
        source_vector_space_digest=payload["source"]["vector_space_digest"],
        target_embedding_binding_payload=target["binding"],
        target_embedding_authority_scope=ModelEmbeddingAuthorityScope.from_payload(
            target["authority_scope"]
        ),
        target_connection_type_digest=target["connection"]["connection_type_digest"],
        desired_settings_revision=payload["desired_settings_revision"],
    )
    scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
    metadata = MemoryRevectorizeJobMetadata.from_binding(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        idempotency_request_digest=base.metadata.payload["idempotency_request_digest"],
        binding=binding,
        authority_scope=scope,
    )
    return _Parts(binding=binding, scope=scope, metadata=metadata)


if __name__ == "__main__":
    unittest.main()
