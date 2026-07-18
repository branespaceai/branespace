from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Barrier

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
)
from branespace.data_layer.sqlite.memory_revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.json_values import to_json_compatible
from branespace.kernel.domain.memory_revectorizations import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_BINDING_SCHEMA_ID,
    MODEL_EMBED_BINDING_SCHEMA_VERSION,
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.domain.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.domain.runtime import JobState

NOW = "2026-07-18T08:00:00Z"
LATER = "2026-07-18T08:00:01Z"
LATEST = "2026-07-18T08:00:02Z"
EXPIRES_AT = "2026-07-19T08:00:00Z"


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


@dataclass(frozen=True)
class _AuthorizationParts:
    binding: MemoryRevectorizeBinding
    scope: MemoryRevectorizeAuthorityScope
    metadata: MemoryRevectorizeJobMetadata


def _parts(
    *,
    provider_id: str = "fixture.memory.revectorize",
    provider_plugin_id: str = "ai.branespace.memory.fixture",
    memory_scope_id: str = "agent.memory.scope.personal.v1",
    memory_scope_digest: str = _digest("3"),
) -> _AuthorizationParts:
    target_provider_id = "fixture.ollama.embedding"
    target_provider_plugin_id = "ai.branespace.provider.ollama"
    target_model_id = "qwen3-embedding:0.6b"
    target_vector_space_digest = _digest("7")
    target_connection_type_id = "ollama.local.runtime"
    target_scope = ModelEmbeddingAuthorityScope.from_parts(
        provider_id=target_provider_id,
        provider_plugin_id=target_provider_plugin_id,
        provider_class=PROVIDER_CLASS_LOCAL_RUNTIME,
        model_id=target_model_id,
        vector_space_digest=target_vector_space_digest,
        data_egress_class=DATA_EGRESS_CLASS_LOCAL_PROCESS,
        connection_type_id=target_connection_type_id,
    )
    target_binding = {
        "schema_id": MODEL_EMBED_BINDING_SCHEMA_ID,
        "schema_version": MODEL_EMBED_BINDING_SCHEMA_VERSION,
        "caller": {
            "plugin_id": provider_plugin_id,
            "activated_manifest_digest": _digest("1"),
        },
        "provider": {
            "provider_id": target_provider_id,
            "provider_plugin_id": target_provider_plugin_id,
            "capability_name": MODEL_EMBED_CAPABILITY_NAME,
            "risk_class": MODEL_EMBED_REQUIRED_RISK_CLASS.value,
            "activated_manifest_digest": _digest("5"),
            "runtime_artifact_revision": _digest("6"),
            "provider_class": PROVIDER_CLASS_LOCAL_RUNTIME,
            "data_egress_class": DATA_EGRESS_CLASS_LOCAL_PROCESS,
            "connection_type_id": target_connection_type_id,
        },
        "contract": {
            "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_EMBED_CONTRACT_ID,
            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
        },
        "model": {"model_id": target_model_id},
        "vector_space": {
            "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            "digest": target_vector_space_digest,
        },
    }
    binding = MemoryRevectorizeBinding.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_activated_manifest_digest=_digest("1"),
        provider_runtime_artifact_revision=_digest("2"),
        memory_scope_id=memory_scope_id,
        memory_scope_digest=memory_scope_digest,
        source_embedding_provider_id="fixture.previous.embedding",
        source_embedding_model_id="nomic-embed-text-v2-moe:latest",
        source_vector_space_digest=_digest("4"),
        target_embedding_binding_payload=target_binding,
        target_embedding_authority_scope=target_scope,
        target_connection_type_digest=_digest("9"),
        desired_settings_revision="settings-revision-7",
    )
    scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
    metadata = MemoryRevectorizeJobMetadata.from_binding(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        idempotency_request_digest=_digest("8"),
        binding=binding,
        authority_scope=scope,
    )
    return _AuthorizationParts(binding=binding, scope=scope, metadata=metadata)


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
    authorization = MemoryRevectorizeJobAuthorization.from_parts(
        job_id=job.id,
        job_metadata=parts.metadata,
        binding=parts.binding,
        authority_scope=parts.scope,
    )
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


def _raw_insert_authorization(
    connection: sqlite3.Connection,
    authorization: MemoryRevectorizeJobAuthorization,
    *,
    authorization_json: str | None = None,
    state: str = "active",
    acquisition_generation: int = 0,
    last_acquired_at: str | None = None,
    cancel_requested_at: str | None = None,
    cutover_reserved_at: str | None = None,
    invalidated_at: str | None = None,
) -> None:
    payload = authorization.payload
    provider = payload["provider"]
    memory_scope = payload["memory_scope"]
    authority_scope = payload["authority_scope"]
    binding = payload["binding"]
    connection.execute(
        """
        INSERT INTO memory_revectorization_job_authorizations (
            job_id,
            authorization_json,
            authorization_digest,
            provider_id,
            provider_plugin_id,
            provider_activated_manifest_digest,
            provider_runtime_artifact_revision,
            memory_scope_id,
            memory_scope_digest,
            authority_scope_schema_id,
            authority_scope_digest,
            binding_schema_id,
            binding_digest,
            state,
            acquisition_generation,
            created_at,
            updated_at,
            last_acquired_at,
            cancel_requested_at,
            cutover_reserved_at,
            invalidated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            authorization.job_id,
            authorization_json or encode_canonical_json(dict(payload)),
            authorization.digest,
            provider["provider_id"],
            provider["provider_plugin_id"],
            provider["activated_manifest_digest"],
            provider["runtime_artifact_revision"],
            memory_scope["memory_scope_id"],
            memory_scope["digest"],
            authority_scope["schema_id"],
            authority_scope["digest"],
            binding["schema_id"],
            binding["digest"],
            state,
            acquisition_generation,
            NOW,
            NOW,
            last_acquired_at,
            cancel_requested_at,
            cutover_reserved_at,
            invalidated_at,
        ),
    )


class MemoryRevectorizationAuthorizationSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.home = Path(self._tmpdir.name) / ".branespace"
        ensure_home(self.home)
        initialize_database(self.home)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteMemoryRevectorizeJobAuthorizationStore(self.connection)

    def test_migration_is_exact_next_version_and_declares_physical_corpus_fence(self) -> None:
        migrations = [migration for migration in load_migrations() if migration.version == "0009"]
        self.assertEqual(len(migrations), 1)
        self.assertEqual(migrations[0].name, "memory_revectorization_job_authorizations")
        indexes = {
            row["name"]: row
            for row in self.connection.execute(
                "PRAGMA index_list(memory_revectorization_job_authorizations)"
            ).fetchall()
        }
        live_index = indexes["memory_revectorization_one_live_build_per_corpus_idx"]
        self.assertEqual(live_index["unique"], 1)
        self.assertEqual(live_index["partial"], 1)
        indexed_columns = tuple(
            row["name"]
            for row in self.connection.execute(
                "PRAGMA index_info(memory_revectorization_one_live_build_per_corpus_idx)"
            ).fetchall()
        )
        self.assertEqual(indexed_columns, ("provider_plugin_id", "memory_scope_id"))

    def test_create_persists_closed_identity_and_initial_lifecycle(self) -> None:
        _, authorization = _create_job_authorization(self.connection)

        record = self.store.create(authorization=authorization, now=NOW)
        reread = self.store.get(authorization.job_id)

        self.assertEqual(reread, record)
        self.assertEqual(record.authorization.payload, authorization.payload)
        self.assertEqual(record.authorization_digest, authorization.digest)
        self.assertEqual(record.provider_id, "fixture.memory.revectorize")
        self.assertEqual(record.provider_plugin_id, "ai.branespace.memory.fixture")
        self.assertEqual(record.memory_scope_id, "agent.memory.scope.personal.v1")
        self.assertEqual(record.memory_scope_digest, _digest("3"))
        self.assertEqual(record.authority_scope_schema_id, "memory.revectorize.authority_scope.v1")
        self.assertIs(record.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)
        self.assertEqual(record.acquisition_generation, 0)
        self.assertEqual(record.created_at, NOW)
        self.assertEqual(record.updated_at, NOW)
        self.assertIsNone(record.last_acquired_at)
        self.assertIsNone(record.cancel_requested_at)
        self.assertIsNone(record.cutover_reserved_at)
        self.assertIsNone(record.invalidated_at)
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "generation and last_acquired_at",
        ):
            replace(record, acquisition_generation=1)

    def test_create_requires_exact_nonterminal_job_and_matching_metadata(self) -> None:
        parts = _parts()
        missing_job_authorization = MemoryRevectorizeJobAuthorization.from_parts(
            job_id="123e4567-e89b-42d3-a456-426614174000",
            job_metadata=parts.metadata,
            binding=parts.binding,
            authority_scope=parts.scope,
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "exact nonterminal Job",
        ):
            self.store.create(authorization=missing_job_authorization, now=NOW)

        _, authorization = _create_job_authorization(self.connection)
        self.connection.execute(
            "UPDATE jobs SET job_type = ? WHERE id = ?",
            ("fixture.other.job", authorization.job_id),
        )
        self.connection.execute(
            "UPDATE jobs SET state = ? WHERE id = ?",
            (JobState.CANCELLED.value, authorization.job_id),
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "exact nonterminal Job",
        ):
            self.store.create(authorization=authorization, now=NOW)

        other_parts = _parts(memory_scope_digest=_digest("a"))
        job = self.runtime.create_job(
            job_type=MEMORY_REVECTORIZE_JOB_TYPE,
            payload=other_parts.metadata.payload,
        )
        mismatched = MemoryRevectorizeJobAuthorization.from_parts(
            job_id=job.id,
            job_metadata=parts.metadata,
            binding=parts.binding,
            authority_scope=parts.scope,
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "metadata does not match",
        ):
            self.store.create(authorization=mismatched, now=NOW)

        exact_metadata, exact_authorization = _create_job_authorization(self.connection)
        forged_payload = to_json_compatible(exact_authorization.payload)
        assert isinstance(forged_payload, dict)
        forged_payload["desired_settings_revision"] = "settings-revision-forged"
        forged = MemoryRevectorizeJobAuthorization.from_payload(forged_payload)
        self.assertEqual(
            forged.payload["job_metadata_digest"],
            exact_metadata.digest,
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "metadata does not match",
        ):
            self.store.create(authorization=forged, now=NOW)

    def test_existing_unit_of_work_atomically_composes_job_idempotency_and_authority(self) -> None:
        transactions = SQLiteUnitOfWork(self.connection)
        registry = SQLiteCommandIdempotencyRegistry(self.connection)
        idempotency_scope = CommandIdempotencyScope(
            command_name="kernel.memory_revectorizations.start",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="local.node.operator",
        )
        parts = _parts()
        job_id: str | None = None

        with (
            self.assertRaisesRegex(RuntimeError, "rollback proof"),
            transactions.transaction(),
        ):
            job = self.runtime.create_job(
                job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                payload=parts.metadata.payload,
            )
            job_id = job.id
            authorization = MemoryRevectorizeJobAuthorization.from_parts(
                job_id=job.id,
                job_metadata=parts.metadata,
                binding=parts.binding,
                authority_scope=parts.scope,
            )
            self.store.create(authorization=authorization, now=NOW)
            registry.reserve(
                scope=idempotency_scope,
                idempotency_key="request-1",
                request_digest=_digest("b"),
                selected_provider_id=authorization.payload["provider"]["provider_id"],
                invocation_id=job.id,
                now=NOW,
                expires_at=EXPIRES_AT,
            )
            raise RuntimeError("rollback proof")

        assert job_id is not None
        self.assertIsNone(self.runtime.get_job(job_id))
        self.assertIsNone(self.store.get(job_id))
        self.assertIsNone(registry.get(scope=idempotency_scope, idempotency_key="request-1"))

    def test_live_build_uniqueness_uses_physical_plugin_scope_not_provider_or_digest(self) -> None:
        _, first = _create_job_authorization(self.connection)
        self.store.create(authorization=first, now=NOW)
        _, renamed_provider = _create_job_authorization(
            self.connection,
            provider_id="fixture.memory.revectorize.renamed",
            memory_scope_digest=_digest("a"),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.store.create(authorization=renamed_provider, now=LATER)

        _, other_plugin = _create_job_authorization(
            self.connection,
            provider_id="fixture.other.memory.revectorize",
            provider_plugin_id="ai.branespace.memory.other",
            memory_scope_digest=_digest("a"),
        )
        other_record = self.store.create(authorization=other_plugin, now=LATER)
        self.assertEqual(other_record.provider_plugin_id, "ai.branespace.memory.other")

        self.store.transition(
            job_id=first.job_id,
            authorization_digest=first.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=LATEST,
        )
        replacement = self.store.create(authorization=renamed_provider, now=LATEST)
        self.assertEqual(replacement.provider_id, "fixture.memory.revectorize.renamed")

    def test_acquisition_generation_fences_stale_contexts(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)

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
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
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
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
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

    def test_job_cannot_terminalize_until_authorization_is_invalidated(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
        self.runtime.update_job_state(
            job_id=authorization.job_id,
            state=JobState.RUNNING,
        )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "invalidated first"):
            self.runtime.update_job_state(
                job_id=authorization.job_id,
                state=JobState.COMPLETED,
            )

        self.store.transition(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=LATER,
        )
        completed = self.runtime.update_job_state(
            job_id=authorization.job_id,
            state=JobState.COMPLETED,
        )
        self.assertEqual(completed.state.value, "completed")

    def test_cutover_reservation_requires_existing_exact_settings_revision(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
        plugin_id = authorization.payload["provider"]["provider_plugin_id"]

        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "settings or lifecycle fence",
        ):
            self.store.reserve_cutover(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=LATER,
            )
        record = self.store.get(authorization.job_id)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertIs(record.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)

        _upsert_plugin_settings(
            self.connection,
            plugin_id=plugin_id,
            revision="settings-revision-drifted",
        )
        with self.assertRaisesRegex(
            MemoryRevectorizationValidationError,
            "settings or lifecycle fence",
        ):
            self.store.reserve_cutover(
                job_id=authorization.job_id,
                authorization_digest=authorization.digest,
                expected_acquisition_generation=0,
                now=LATER,
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "UPDATE memory_revectorization_job_authorizations "
                "SET state = 'cutover_reserved', cutover_reserved_at = ?, updated_at = ? "
                "WHERE job_id = ?",
                (LATER, LATER, authorization.job_id),
            )

    def test_cutover_reservation_temporarily_fences_exact_memory_plugin_settings(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)
        plugin_id = authorization.payload["provider"]["provider_plugin_id"]
        coordinate = ("plugin", plugin_id, "kernel.plugin_settings.document.v1")
        sealed_revision = authorization.payload["desired_settings_revision"]
        _upsert_plugin_settings(
            self.connection,
            plugin_id=plugin_id,
            revision=sealed_revision,
        )
        reserved = self.store.reserve_cutover(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_acquisition_generation=0,
            now=LATER,
        )
        self.assertIs(reserved.state, MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED)

        with self.assertRaisesRegex(sqlite3.IntegrityError, "reserves plugin settings"):
            self.connection.execute(
                "UPDATE settings SET value_json = ? "
                "WHERE scope_type = ? AND scope_id = ? AND key = ?",
                ('{"revision":"during-cutover"}', *coordinate),
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "reserves plugin settings"):
            self.connection.execute(
                "DELETE FROM settings WHERE scope_type = ? AND scope_id = ? AND key = ?",
                coordinate,
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "reserves plugin settings"):
            _upsert_plugin_settings(
                self.connection,
                plugin_id=plugin_id,
                revision="settings-revision-upsert-during-cutover",
            )
        target_row = self.connection.execute(
            "SELECT value_json FROM settings WHERE scope_type = ? AND scope_id = ? AND key = ?",
            coordinate,
        ).fetchone()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "reserves plugin settings"):
            self.connection.execute(
                "INSERT OR REPLACE INTO settings (scope_type, scope_id, key, value_json) "
                "VALUES (?, ?, ?, ?)",
                (*coordinate, target_row["value_json"]),
            )

        unrelated_plugin_id = "ai.branespace.memory.unrelated"
        _upsert_plugin_settings(
            self.connection,
            plugin_id=unrelated_plugin_id,
            revision="unrelated-revision-1",
        )
        _upsert_plugin_settings(
            self.connection,
            plugin_id=unrelated_plugin_id,
            revision="unrelated-revision-2",
        )
        unrelated = SQLitePluginSettingsStore(self.connection).get(plugin_id=unrelated_plugin_id)
        self.assertIsNotNone(unrelated)
        assert unrelated is not None
        self.assertEqual(unrelated.revision, "unrelated-revision-2")
        self.connection.execute(
            "DELETE FROM settings WHERE scope_type = ? AND scope_id = ? AND key = ?",
            ("plugin", unrelated_plugin_id, "kernel.plugin_settings.document.v1"),
        )
        self.assertIsNone(
            SQLitePluginSettingsStore(self.connection).get(plugin_id=unrelated_plugin_id)
        )

        self.store.transition(
            job_id=authorization.job_id,
            authorization_digest=authorization.digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
            expected_acquisition_generation=0,
            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
            now=LATEST,
        )
        _upsert_plugin_settings(
            self.connection,
            plugin_id=plugin_id,
            revision="settings-revision-after-cutover",
        )
        after = SQLitePluginSettingsStore(self.connection).get(plugin_id=plugin_id)
        self.assertIsNotNone(after)
        assert after is not None
        self.assertEqual(after.revision, "settings-revision-after-cutover")

    def test_memory_revectorization_job_without_authorization_cannot_terminalize(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.runtime.update_job_state(
            job_id=authorization.job_id,
            state=JobState.RUNNING,
        )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "invalidated first"):
            self.runtime.update_job_state(
                job_id=authorization.job_id,
                state=JobState.FAILED,
            )

    def test_database_requires_canonical_initial_lifecycle_and_closed_json_members(self) -> None:
        _, invalid_lifecycle = _create_job_authorization(self.connection)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "must begin active"):
            _raw_insert_authorization(
                self.connection,
                invalid_lifecycle,
                state="invalidated",
                invalidated_at=NOW,
            )

        _, missing_member = _create_job_authorization(
            self.connection,
            provider_plugin_id="ai.branespace.memory.other",
            provider_id="fixture.other.memory.revectorize",
        )
        malformed_payload = to_json_compatible(missing_member.payload)
        assert isinstance(malformed_payload, dict)
        del malformed_payload["binding"]
        with self.assertRaises(sqlite3.IntegrityError):
            _raw_insert_authorization(
                self.connection,
                missing_member,
                authorization_json=encode_canonical_json(malformed_payload),
            )

        _, mismatched_target = _create_job_authorization(
            self.connection,
            provider_plugin_id="ai.branespace.memory.third",
            provider_id="fixture.third.memory.revectorize",
        )
        mismatched_target_payload = to_json_compatible(mismatched_target.payload)
        assert isinstance(mismatched_target_payload, dict)
        target_embedding = mismatched_target_payload["target_embedding"]
        assert isinstance(target_embedding, dict)
        target_binding = target_embedding["binding"]
        assert isinstance(target_binding, dict)
        target_binding["digest"] = _digest("c")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "Job mismatch"):
            _raw_insert_authorization(
                self.connection,
                mismatched_target,
                authorization_json=encode_canonical_json(mismatched_target_payload),
            )

    def test_database_rejects_delete_identity_mutation_and_invalid_state_jump(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)

        statements = (
            (
                "DELETE FROM memory_revectorization_job_authorizations WHERE job_id = ?",
                (authorization.job_id,),
            ),
            (
                "UPDATE memory_revectorization_job_authorizations SET provider_id = ? WHERE job_id = ?",
                ("fixture.memory.other", authorization.job_id),
            ),
            (
                "UPDATE memory_revectorization_job_authorizations "
                "SET state = 'invalidated', invalidated_at = ?, acquisition_generation = 1, "
                "last_acquired_at = ? WHERE job_id = ?",
                (LATER, LATER, authorization.job_id),
            ),
        )
        for statement, parameters in statements:
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(statement, parameters)

        record = self.store.get(authorization.job_id)
        self.assertIsNotNone(record)
        assert record is not None
        self.assertIs(record.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)
        self.assertEqual(record.acquisition_generation, 0)

    def test_foreign_key_is_exact_job_id_and_authorization_row_cannot_outlive_job(self) -> None:
        _, authorization = _create_job_authorization(self.connection)
        self.store.create(authorization=authorization, now=NOW)

        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute("DELETE FROM jobs WHERE id = ?", (authorization.job_id,))
        self.assertEqual(self.connection.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
