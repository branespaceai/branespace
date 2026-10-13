from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

from .dtos import _EligibleMemoryRevectorizationEmbeddingTarget

__all__: tuple[str, ...] = ()


class _MemoryRevectorizationStartUnavailable(RuntimeError):
    pass


class _MemoryRevectorizationSettingsRevisionConflict(RuntimeError):
    pass


class _MemoryRevectorizationTargetAuthorityDenied(RuntimeError):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationDesiredTarget:
    schema_artifact: PluginSettingsSchemaArtifact = field(repr=False)
    settings_snapshot: PluginSettingsSnapshotResult = field(repr=False)
    selector: PluginSettingsModelSelector = field(repr=False)


def _resolve_desired_target(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    source_roots: tuple[Path, ...],
    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    expected_revision: str,
) -> _MemoryRevectorizationDesiredTarget:
    artifact = resolve_activated_plugin_settings_schema(
        storage_provider=storage_provider,
        home=app_home,
        plugin_source_roots=source_roots,
        plugin_id=provider.provider_plugin_id,
    )
    inspection = get_plugin_settings(
        storage_provider=storage_provider,
        home=app_home,
        plugin_id=provider.provider_plugin_id,
    )
    if (
        type(artifact) is not PluginSettingsSchemaArtifact
        or type(inspection) is not PluginSettingsInspectResult
        or type(inspection.snapshot) is not PluginSettingsSnapshotResult
    ):
        raise _MemoryRevectorizationStartUnavailable
    snapshot = inspection.snapshot
    if snapshot.revision != expected_revision:
        raise _MemoryRevectorizationSettingsRevisionConflict
    if (
        artifact.plugin_id != provider.provider_plugin_id
        or artifact.plugin_version != provider.plugin_version
        or artifact.manifest_digest != provider.provider_activated_manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
    ):
        raise _MemoryRevectorizationStartUnavailable
    document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if len(selectors) != 1 or type(selectors[0]) is not PluginSettingsModelSelector:
        raise _MemoryRevectorizationStartUnavailable
    return _MemoryRevectorizationDesiredTarget(
        schema_artifact=artifact,
        settings_snapshot=snapshot,
        selector=selectors[0],
    )


def _require_target_binding_matches_eligibility(
    *,
    target_binding: ModelEmbeddingOperationBindingContext,
    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget,
    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> None:
    if (
        type(target_binding) is not ModelEmbeddingOperationBindingContext
        or type(eligibility) is not _EligibleMemoryRevectorizationEmbeddingTarget
        or target_binding.caller_plugin_id != provider.provider_plugin_id
        or target_binding.caller_activated_manifest_digest
        != provider.provider_activated_manifest_digest
        or target_binding.provider_id != eligibility.provider_id
        or target_binding.provider_plugin_id != eligibility.provider_plugin_id
        or target_binding.model_id != eligibility.model_id
        or target_binding.capability_name != eligibility.capability_name
        or target_binding.risk_class != eligibility.risk_class
        or target_binding.provider_class != eligibility.provider_class
        or target_binding.data_egress_class != eligibility.data_egress_class
        or target_binding.connection_type_id != eligibility.connection_type_id
    ):
        raise _MemoryRevectorizationStartUnavailable


def _target_scope_from_binding(
    binding: ModelEmbeddingOperationBindingContext,
) -> ModelEmbeddingAuthorityScope:
    try:
        return ModelEmbeddingAuthorityScope.from_parts(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_class=binding.provider_class,
            model_id=binding.model_id,
            vector_space_digest=binding.vector_space_digest,
            data_egress_class=binding.data_egress_class,
            connection_type_id=binding.connection_type_id,
        )
    except ModelEmbeddingAuthorityValidationError:
        raise _MemoryRevectorizationStartUnavailable from None


def _child_grant(
    *,
    caller_plugin_id: str,
    target_scope: ModelEmbeddingAuthorityScope,
) -> ScopedPermissionGrant:
    return ScopedPermissionGrant(
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
        authority_scope_schema_id=target_scope.schema_id,
        authority_scope_digest=target_scope.digest,
    )


def _require_active_child_grant(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    grant: ScopedPermissionGrant,
    target_scope: ModelEmbeddingAuthorityScope,
) -> None:
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            record, _ = session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
    except ScopedPermissionGrantReadError:
        raise _MemoryRevectorizationStartUnavailable from None
    if not _active_grant_matches(
        record,
        grant=grant,
        target_scope=target_scope,
    ):
        raise _MemoryRevectorizationTargetAuthorityDenied


def _active_grant_matches(
    record: ScopedPermissionGrantRecord | None,
    *,
    grant: ScopedPermissionGrant,
    target_scope: ModelEmbeddingAuthorityScope,
) -> bool:
    try:
        return (
            type(record) is ScopedPermissionGrantRecord
            and record.status is ScopedPermissionGrantStatus.ACTIVE
            and record.to_grant() == grant
            and record.authority_scope == target_scope.payload
            and record.authority_scope_digest == target_scope.digest
        )
    except Exception:
        return False
