from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.runtime.context import (
    RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
    RelevanceHostProjectionWorkerOperationBindingContext,
    _seal_relevance_host_projection_worker_context,
    _valid_query_inputs,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMigration,
    RelevanceProviderDatabaseMode,
    RelevanceProviderDatabaseOperationBinding,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
)


class RelevanceProviderContextTests(unittest.TestCase):
    def test_private_query_input_membrane_enforces_every_contract_bound(self) -> None:
        accepted = ("a",) * MAX_RELEVANCE_QUERY_TEXT_ITEMS
        self.assertTrue(_valid_query_inputs(accepted))
        self.assertTrue(_valid_query_inputs(("a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,)))
        rejected = (
            (),
            ("a",) * (MAX_RELEVANCE_QUERY_TEXT_ITEMS + 1),
            ("a" * (MAX_RELEVANCE_QUERY_TEXT_CHARACTERS + 1),),
            (
                "a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "b" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "c",
            ),
            ("\ud800",),
            (object(),),
        )
        for value in rejected:
            with self.subTest(value_type=type(value[0]).__name__ if value else "empty"):
                self.assertFalse(_valid_query_inputs(value))

    def test_recovery_worker_context_exposes_no_embedding_authority(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        migration = PluginMigration(
            migration_path="migrations/001_relevance.sql",
            sql="CREATE TABLE recovery_proofs (digest TEXT PRIMARY KEY);",
        )
        connection = connect_plugin_database(
            plugin_database_path(home, plugin_id="ai.branespace.relevance.fixture")
        )
        try:
            run_plugin_migrations(
                connection,
                plugin_id="ai.branespace.relevance.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                migrations=(migration,),
            )
        finally:
            connection.close()
        database = SQLiteRelevanceProviderDatabaseController(
            binding=seal_existing_relevance_provider_database(
                app_home=home,
                binding=RelevanceProviderDatabaseOperationBinding(
                    provider_id="ai.branespace.relevance.fixture.query",
                    provider_plugin_id="ai.branespace.relevance.fixture",
                    plugin_version="1.0.0",
                    activated_manifest_digest=_digest("1"),
                    runtime_artifact_revision=_digest("2"),
                    provider_runtime_artifact_digest=_digest("3"),
                    operation_binding_digest=_digest("4"),
                    mode=RelevanceProviderDatabaseMode.MAINTENANCE,
                    migrations=(
                        RelevanceProviderDatabaseMigration(
                            migration_path=migration.migration_path,
                            checksum=migration.checksum,
                        ),
                    ),
                ),
            )
        )
        context = _seal_relevance_host_projection_worker_context(
            operation_binding_context=_worker_binding(),
            provider_database=database,
            vector_space=None,
            embed_documents=None,
        )
        try:
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_documents(text_inputs=("must not reach a model",))
            with self.assertRaises(RuntimeConnectionResolutionError):
                _ = context.vector_space
            context.provider_database.with_transaction(
                lambda private: private.execute(
                    "INSERT INTO recovery_proofs (digest) VALUES (?)",
                    (_digest("5"),),
                )
            )
        finally:
            context._revoke()


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _worker_binding() -> RelevanceHostProjectionWorkerOperationBindingContext:
    return RelevanceHostProjectionWorkerOperationBindingContext(
        schema_id=RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
        schema_version=1,
        operation_id="00000000-0000-4000-8000-000000000161",
        operation_digest=_digest("1"),
        job_id="00000000-0000-4000-8000-000000000162",
        operation_kind="finalize",
        operation_route_digest=_digest("2"),
        maintenance_route_digest=_digest("3"),
        maintenance_authority_scope_digest=_digest("4"),
        source_authority_id="kernel.domain_records/core_local",
        authority_binding_digest=_digest("8"),
        privacy_scope_digest=_digest("9"),
        tenant_scope_digest=_digest("a"),
        target_authority_id="crm.records/local",
        source_corpus_id="kernel.domain_records",
        source_plugin_id="crm.records",
        provider_id="ai.branespace.relevance.fixture.query",
        provider_plugin_id="ai.branespace.relevance.fixture",
        provider_runtime_artifact_digest=_digest("5"),
        worker_facet_id="relevance.projection.host_local.worker.v1",
        target_generation_digest=_digest("6"),
        base_generation=None,
        base_generation_digest=None,
        target_corpus_revision=1,
        from_revision=1,
        through_revision=1,
        batch_digest=None,
    )


if __name__ == "__main__":
    unittest.main()
