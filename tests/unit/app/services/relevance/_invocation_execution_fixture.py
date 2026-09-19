from __future__ import annotations

from pathlib import Path

from branespace.app.services.relevance.runtime.context import (
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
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
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from tests.contract.relevance._query_v1_test_support import _sha


def local_execution_binding(
    home: Path,
    *,
    provider_plugin_id: str,
    plugin_version: str,
    manifest_digest: str,
    runtime_artifact_revision: str,
    embed_calls: list[tuple[str, ...]],
) -> RelevanceQueryLocalExecutionBinding:
    migration = PluginMigration(
        migration_path="migrations/001_relevance.sql",
        sql="CREATE TABLE claims (value TEXT PRIMARY KEY);",
    )
    connection = connect_plugin_database(plugin_database_path(home, plugin_id=provider_plugin_id))
    try:
        run_plugin_migrations(
            connection,
            plugin_id=provider_plugin_id,
            plugin_version=plugin_version,
            manifest_digest=manifest_digest,
            migrations=(migration,),
        )
    finally:
        connection.close()
    vector_space = ModelEmbeddingVectorSpace.from_parts(
        provider_id="ai.branespace.models.fixture.embed",
        provider_plugin_id="ai.branespace.models.fixture",
        provider_artifact_digest=_sha("1"),
        model_id="fixture-embed",
        revision_kind="immutable",
        revision_id="fixture-embed-v1",
        dimensions=3,
        query_preprocessing_id="fixture.query.v1",
        document_preprocessing_id="fixture.document.v1",
        normalization="unit_l2",
    )

    def open_database(
        operation: RelevanceQueryOperationBindingContext,
        authority_guard: object,
    ) -> SQLiteRelevanceProviderDatabaseController:
        def revalidate() -> None:
            if not callable(authority_guard) or authority_guard() is not True:
                raise RuntimeError("operation authority unavailable")

        database_binding = seal_existing_relevance_provider_database(
            app_home=home,
            binding=RelevanceProviderDatabaseOperationBinding(
                provider_id=operation.provider_id,
                provider_plugin_id=operation.provider_plugin_id,
                plugin_version=plugin_version,
                activated_manifest_digest=manifest_digest,
                runtime_artifact_revision=runtime_artifact_revision,
                provider_runtime_artifact_digest=operation.provider_runtime_artifact_digest,
                operation_binding_digest=operation.request_digest,
                mode=RelevanceProviderDatabaseMode.READ,
                migrations=(
                    RelevanceProviderDatabaseMigration(
                        migration_path=migration.migration_path,
                        checksum=migration.checksum,
                    ),
                ),
            ),
        )
        return SQLiteRelevanceProviderDatabaseController(
            binding=database_binding,
            revalidate=revalidate,
        )

    def embed_query(
        _operation: RelevanceQueryOperationBindingContext,
        text_inputs: tuple[str, ...],
        authority_guard: object,
    ) -> tuple[float, ...]:
        if not callable(authority_guard) or authority_guard() is not True:
            raise RuntimeError("operation authority unavailable")
        embed_calls.append(text_inputs)
        return (1.0, 0.0, 0.0)

    return RelevanceQueryLocalExecutionBinding(
        vector_space=vector_space,
        open_provider_database=open_database,
        embed_query=embed_query,
        revalidate_currentness=lambda: None,
    )


__all__ = ("local_execution_binding",)
