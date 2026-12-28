from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.operator.cancel as cancel_commands
from branespace.app.services.memory.revectorizations.operator.cancel import (
    _cancel_memory_revectorization_from_local_http,
    cancel_memory_revectorization_from_local_operator,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    JobState,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.support.memory.revectorization.acquisition import (
    NOW,
    _create_job_authorization,
    _make_terminal_state,
    _Parts,
    _parts,
)
from tests.support.substrate.home import initialized_home

HTTP_AUTHORITY_SCOPE = "fixture.local.http.verified-authority.v1"
HTTP_IDEMPOTENCY_KEY = "fixture-memory-revectorization-cancel"


class MemoryRevectorizationCancelCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = initialized_home(Path(temporary_directory.name))

    def test_http_completion_failure_rolls_back_reservation_and_cancel_cas(self) -> None:
        _, job, _ = _create_job_authorization(self.home)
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
        parts, job, authorization = _create_job_authorization(self.home)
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
                _, job, authorization = _create_job_authorization(self.home)
                _make_terminal_state(
                    self.home,
                    job=job,
                    authorization=authorization,
                    terminal_state=terminal_state,
                )
                before = self._core_counts()

                result = self._cli_cancel(job.id)

                self.assertEqual(result.result_state, "already_terminal")
                self.assertEqual(result.job_state, terminal_state.value)
                self.assertEqual(result.authorization_state, "invalidated")
                self.assertEqual(self._core_counts(), before)

    def test_commit_outcome_unknown_is_distinct_and_claims_no_persisted_state(self) -> None:
        _, job, _ = _create_job_authorization(self.home)
        original_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def transaction_with_unknown_commit(
            self: SQLiteUnitOfWork, *, defer_unstarted: bool = False
        ):
            with original_transaction(self, defer_unstarted=defer_unstarted) as scope:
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
        _, job, _ = _create_job_authorization(self.home)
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
