"""Prepare exact relevance provider-private database operation bindings."""

from __future__ import annotations

from pathlib import Path

from branespace.data_layer.sqlite.extensions.plugins.migrations import load_plugin_migrations
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMigration,
    RelevanceProviderDatabaseMode,
    RelevanceProviderDatabaseOperationBinding,
    SQLiteRelevanceProviderDatabaseBinding,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)


class RelevanceProviderDatabasePreparationUnavailable(RuntimeError):
    """Raised when an exact activated provider database cannot be prepared."""


def prepare_relevance_provider_database_binding(
    *,
    app_home: Path,
    activated_provider: ActivatedPluginManifest,
    provider_id: str,
    provider_plugin_id: str,
    provider_runtime_artifact_digest: str,
    operation_binding_digest: str,
    mode: RelevanceProviderDatabaseMode,
) -> SQLiteRelevanceProviderDatabaseBinding:
    """Derive migrations from one exact activated artifact and seal its own DB.

    Lifecycle/runtime selection remains the caller's responsibility.  This
    function accepts the resulting immutable activated record rather than
    caller-supplied migration identities, then loads and seals the exact files
    declared by that record.
    """

    try:
        if (
            type(activated_provider) is not ActivatedPluginManifest
            or activated_provider.plugin_id != provider_plugin_id
            or activated_provider.manifest.id != provider_plugin_id
            or activated_provider.manifest.version != activated_provider.version
            or activated_provider.runtime_artifact_revision is None
            or type(mode) is not RelevanceProviderDatabaseMode
        ):
            raise ValueError
        migrations = load_plugin_migrations(
            plugin_root=Path(activated_provider.manifest_path).parent,
            migration_paths=activated_provider.manifest.migrations,
        )
        operation = RelevanceProviderDatabaseOperationBinding(
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            plugin_version=activated_provider.version,
            activated_manifest_digest=activated_provider.manifest_digest,
            runtime_artifact_revision=activated_provider.runtime_artifact_revision,
            provider_runtime_artifact_digest=provider_runtime_artifact_digest,
            operation_binding_digest=operation_binding_digest,
            mode=mode,
            migrations=tuple(
                RelevanceProviderDatabaseMigration(
                    migration_path=migration.migration_path,
                    checksum=migration.checksum,
                )
                for migration in migrations
            ),
        )
        return seal_existing_relevance_provider_database(
            app_home=app_home,
            binding=operation,
        )
    except Exception:
        raise RelevanceProviderDatabasePreparationUnavailable(
            "relevance provider database preparation unavailable."
        ) from None


def open_relevance_provider_database_controller(
    *,
    binding: SQLiteRelevanceProviderDatabaseBinding,
    revalidate,
    deadline_seconds: float = 5.0,
) -> SQLiteRelevanceProviderDatabaseController:
    """Open one revocable controller with mandatory exact-currentness checks."""

    if not callable(revalidate):
        raise RelevanceProviderDatabasePreparationUnavailable(
            "relevance provider database preparation unavailable."
        )
    try:
        return SQLiteRelevanceProviderDatabaseController(
            binding=binding,
            revalidate=revalidate,
            deadline_seconds=deadline_seconds,
        )
    except Exception:
        raise RelevanceProviderDatabasePreparationUnavailable(
            "relevance provider database preparation unavailable."
        ) from None


__all__ = (
    "RelevanceProviderDatabasePreparationUnavailable",
    "open_relevance_provider_database_controller",
    "prepare_relevance_provider_database_binding",
)
