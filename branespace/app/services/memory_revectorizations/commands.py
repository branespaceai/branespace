from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryActiveGenerationPinState,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _memory_revectorization_start_runtime_fence,
    _MemoryRevectorizationStartSourceEvidence,
    _read_memory_revectorization_start_source_evidence,
)
from branespace.app.services.memory_operations.dtos import (
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    MemoryScopeProfile,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.app.services.plugin_settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.plugin_settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.memory_revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.permissions.scoped_store import (
    ScopedPermissionGrantReadError,
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grant_snapshot,
)
from branespace.data_layer.sqlite.plugin_settings.store import (
    PluginSettingsStorageError,
    SQLitePluginSettingsStore,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MemorySettingsActionHostCommandName,
)
from branespace.kernel.domain.memory_revectorizations import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
    ModelEmbeddingAuthorityValidationError,
)
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.runtime import Job, JobState
from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.runtime.service import RuntimeService

from .dtos import (
    MemoryRevectorizationStartResult,
    _EligibleMemoryRevectorizationEmbeddingTarget,
)
from .queries import _inspect_memory_revectorization_target_eligibility

__all__ = ("start_memory_revectorization_from_local_operator",)

MEMORY_REVECTORIZATION_START_COMMAND = (
    MemorySettingsActionHostCommandName.START_REVECTORIZATION.value
)
MEMORY_REVECTORIZATION_START_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MEMORY_REVECTORIZATION_START_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)

IDEMPOTENCY_TTL = timedelta(hours=24)

STARTED_REASON = "Memory revectorization Job queued."
ALREADY_ACTIVE_REASON = "Memory revectorization target is already active."
NO_GENERATION_REASON = "Memory revectorization has no active generation."
INPUT_INVALID_REASON = "Memory revectorization start input is invalid."
UNAVAILABLE_REASON = "Memory revectorization start is unavailable."
REVISION_CONFLICT_REASON = "Memory revectorization settings revision conflict."
AUTHORITY_DENIED_REASON = "Exact active model embedding authority is required."
LIVE_BUILD_CONFLICT_REASON = "A Memory revectorization build is already active."
OUTCOME_UNKNOWN_REASON = "Memory revectorization start outcome is unknown."
IDEMPOTENCY_CONFLICT_REASON = "Memory revectorization idempotency key conflicts."

_ONE_LIVE_BUILD_CONSTRAINT = (
    "UNIQUE constraint failed: "
    "memory_revectorization_job_authorizations.provider_plugin_id, "
    "memory_revectorization_job_authorizations.memory_scope_id"
)


class _MemoryRevectorizationStartUnavailable(RuntimeError):
    pass


class _MemoryRevectorizationSettingsRevisionConflict(RuntimeError):
    pass


class _MemoryRevectorizationTargetAuthorityDenied(RuntimeError):
    pass


class _MemoryRevectorizationIdempotencyReplay(BaseException):
    def __init__(self, reservation: CommandIdempotencyReservationResult) -> None:
        super().__init__()
        self.reservation = reservation


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationSourceFingerprint:
    embedding_provider_id: str
    embedding_model_id: str
    vector_space_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartSource:
    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding = field(repr=False)
    source: _MemoryRevectorizationSourceFingerprint | None = field(repr=False)
    evidence: _MemoryRevectorizationStartSourceEvidence = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationDesiredTarget:
    schema_artifact: PluginSettingsSchemaArtifact = field(repr=False)
    settings_snapshot: PluginSettingsSnapshotResult = field(repr=False)
    selector: PluginSettingsModelSelector = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class _PreparedMemoryRevectorizationStart:
    app_home: Path
    source_roots: tuple[Path, ...] = field(repr=False)
    command_origin: str
    actor_id: str | None
    requested_provider_id: str
    memory_scope_id: str
    expected_settings_revision: str
    desired_target: _MemoryRevectorizationDesiredTarget = field(repr=False)
    target_scope: ModelEmbeddingAuthorityScope = field(repr=False)
    child_grant: ScopedPermissionGrant = field(repr=False)
    binding: MemoryRevectorizeBinding = field(repr=False)
    authority_scope: MemoryRevectorizeAuthorityScope = field(repr=False)
    job_metadata: MemoryRevectorizeJobMetadata = field(repr=False)
    idempotency_scope: CommandIdempotencyScope | None = field(repr=False)
    idempotency_key: str | None = field(repr=False)
    same_target: bool


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationPersistenceResult:
    state: str
    reason: str
    job: Job | None
    idempotency_state: str | None = None
    idempotency_reason: str | None = None
    idempotency_record_state: str | None = None


def utc_now() -> datetime:
    return datetime.now(UTC)


def start_memory_revectorization_from_local_operator(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    memory_provider_id: str,
    memory_scope_id: str,
    expected_settings_revision: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> MemoryRevectorizationStartResult:
    """Admit one trusted local-CLI start without command-idempotency state."""

    return _start_memory_revectorization(
        home=home,
        mounted_runtime=mounted_runtime,
        memory_provider_id=memory_provider_id,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=expected_settings_revision,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        verified_http_authority_scope=None,
        idempotency_key=None,
    )


def _start_memory_revectorization_from_local_http(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    memory_provider_id: str,
    memory_scope_id: str,
    expected_settings_revision: str,
    plugin_source_roots: Iterable[Path],
    verified_authority_scope: str,
    idempotency_key: str,
    actor_id: str | None = None,
) -> MemoryRevectorizationStartResult:
    """Host-only HTTP admission after bearer verification by the surface."""

    return _start_memory_revectorization(
        home=home,
        mounted_runtime=mounted_runtime,
        memory_provider_id=memory_provider_id,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=expected_settings_revision,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        verified_http_authority_scope=verified_authority_scope,
        idempotency_key=idempotency_key,
    )


def _start_memory_revectorization(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    memory_provider_id: str,
    memory_scope_id: str,
    expected_settings_revision: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None,
    command_origin: str,
    verified_http_authority_scope: str | None,
    idempotency_key: str | None,
) -> MemoryRevectorizationStartResult:
    app_home: Path | None = None
    safe_provider_id = _safe_output_text(memory_provider_id)
    safe_scope_id = _safe_output_text(memory_scope_id)
    safe_revision = _safe_output_text(expected_settings_revision)
    try:
        decision = MEMORY_REVECTORIZATION_START_POLICY.require_allowed(
            CommandRequest(
                command_name=MEMORY_REVECTORIZATION_START_COMMAND,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
        normalized_provider_id = _require_identifier(memory_provider_id)
        scope_profile = MemoryScopeProfile(memory_scope_id)
        normalized_revision = validate_plugin_settings_revision(expected_settings_revision)
        if normalized_revision is None:
            raise ValueError
        source_roots = _snapshot_source_roots(plugin_source_roots)
        app_home = resolve_home(home)
        if not database_path(app_home).is_file():
            raise _MemoryRevectorizationStartUnavailable
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise _MemoryRevectorizationStartUnavailable
        normalized_http_scope, normalized_key = _validate_http_inputs(
            command_origin=command_origin,
            verified_authority_scope=verified_http_authority_scope,
            idempotency_key=idempotency_key,
        )
    except _MemoryRevectorizationStartUnavailable:
        return _result(
            app_home=app_home,
            command_origin=command_origin,
            provider_id=safe_provider_id,
            memory_scope_id=safe_scope_id,
            expected_revision=safe_revision,
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )
    except CommandPolicyDenied, CommandValidationError, PluginSettingsValidationError, ValueError:
        return _result(
            app_home=app_home,
            command_origin=command_origin,
            provider_id=safe_provider_id,
            memory_scope_id=safe_scope_id,
            expected_revision=safe_revision,
            state="input_invalid",
            reason=INPUT_INVALID_REASON,
        )

    try:
        start_source = _read_memory_revectorization_start_source(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=normalized_provider_id,
            memory_scope=scope_profile,
        )
    except Exception:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )
    if start_source.source is None:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="no_generation",
            reason=NO_GENERATION_REASON,
        )

    try:
        desired_target = _resolve_desired_target(
            app_home=app_home,
            source_roots=source_roots,
            provider=start_source.provider,
            expected_revision=normalized_revision,
        )
    except _MemoryRevectorizationSettingsRevisionConflict:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="revision_conflict",
            reason=REVISION_CONFLICT_REASON,
        )
    except Exception:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )

    try:
        eligibility = _inspect_memory_revectorization_target_eligibility(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            provider_id=desired_target.selector.provider_id,
            model_id=desired_target.selector.model_id,
        )
        target_binding = resolve_model_embedding_operation_binding(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            caller_plugin_id=start_source.provider.provider_plugin_id,
            provider_id=eligibility.provider_id,
            model_id=eligibility.model_id,
        )
        _require_target_binding_matches_eligibility(
            target_binding=target_binding,
            eligibility=eligibility,
            provider=start_source.provider,
        )
        target_scope = _target_scope_from_binding(target_binding)
        child_grant = _child_grant(
            caller_plugin_id=start_source.provider.provider_plugin_id,
            target_scope=target_scope,
        )
        _require_active_child_grant(
            app_home=app_home,
            grant=child_grant,
            target_scope=target_scope,
        )
        binding = MemoryRevectorizeBinding.from_parts(
            provider_id=start_source.provider.provider_id,
            provider_plugin_id=start_source.provider.provider_plugin_id,
            provider_activated_manifest_digest=(
                start_source.provider.provider_activated_manifest_digest
            ),
            provider_runtime_artifact_revision=(
                start_source.provider.provider_runtime_artifact_revision
            ),
            memory_scope_id=scope_profile.memory_scope_id,
            memory_scope_digest=start_source.provider.memory_scope_digest,
            source_embedding_provider_id=start_source.source.embedding_provider_id,
            source_embedding_model_id=start_source.source.embedding_model_id,
            source_vector_space_digest=start_source.source.vector_space_digest,
            target_embedding_binding_payload=target_binding.payload,
            target_embedding_authority_scope=target_scope,
            target_connection_type_digest=eligibility.connection_type_digest,
            desired_settings_revision=normalized_revision,
        )
        authority_scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
        idempotency_scope = _idempotency_scope(
            command_origin=decision.origin,
            authority_scope=(
                authority_scope.digest if normalized_http_scope is None else normalized_http_scope
            ),
            provider_id=normalized_provider_id,
        )
        request_digest = _start_request_digest(
            scope=idempotency_scope,
            binding=binding,
            authority_scope=authority_scope,
        )
        job_metadata = MemoryRevectorizeJobMetadata.from_binding(
            command_origin=decision.origin,
            idempotency_request_digest=request_digest,
            binding=binding,
            authority_scope=authority_scope,
        )
        same_target = _source_matches_target(
            source=start_source.source,
            target=target_binding,
        )
        prepared = _PreparedMemoryRevectorizationStart(
            app_home=app_home,
            source_roots=source_roots,
            command_origin=decision.origin,
            actor_id=actor_id,
            requested_provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_settings_revision=normalized_revision,
            desired_target=desired_target,
            target_scope=target_scope,
            child_grant=child_grant,
            binding=binding,
            authority_scope=authority_scope,
            job_metadata=job_metadata,
            idempotency_scope=(
                idempotency_scope if decision.origin == LOCAL_HTTP_COMMAND_ORIGIN else None
            ),
            idempotency_key=normalized_key,
            same_target=same_target,
        )
    except _MemoryRevectorizationTargetAuthorityDenied:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="authority_denied",
            reason=AUTHORITY_DENIED_REASON,
        )
    except Exception:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )

    try:
        with _memory_revectorization_start_runtime_fence(start_source.evidence):
            persisted = _persist_start(prepared)
    except Exception:
        return _result(
            app_home=app_home,
            command_origin=decision.origin,
            provider_id=normalized_provider_id,
            memory_scope_id=scope_profile.memory_scope_id,
            expected_revision=normalized_revision,
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )
    return _result(
        app_home=prepared.app_home,
        command_origin=prepared.command_origin,
        provider_id=prepared.requested_provider_id,
        memory_scope_id=prepared.memory_scope_id,
        expected_revision=prepared.expected_settings_revision,
        state=persisted.state,
        reason=persisted.reason,
        job=persisted.job,
        idempotency_state=persisted.idempotency_state,
        idempotency_reason=persisted.idempotency_reason,
        idempotency_record_state=persisted.idempotency_record_state,
    )


def _read_memory_revectorization_start_source(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    memory_scope: MemoryScopeProfile,
) -> _MemoryRevectorizationStartSource:
    scope_digest = scoped_authority_scope_digest(
        {
            "schema_id": MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
            "memory_scope_id": memory_scope.memory_scope_id,
        }
    )
    evidence = _read_memory_revectorization_start_source_evidence(
        home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        provider_id=provider_id,
        memory_scope_id=memory_scope.memory_scope_id,
        memory_scope_digest=scope_digest,
    )
    if type(evidence) is not _MemoryRevectorizationStartSourceEvidence:
        raise _MemoryRevectorizationStartUnavailable
    if evidence.state is _MemoryActiveGenerationPinState.EMPTY:
        return _MemoryRevectorizationStartSource(
            provider=evidence.provider,
            source=None,
            evidence=evidence,
        )
    if (
        evidence.state is not _MemoryActiveGenerationPinState.ACTIVE
        or type(evidence.embedding_provider_id) is not str
        or type(evidence.embedding_model_id) is not str
        or type(evidence.vector_space_digest) is not str
    ):
        raise _MemoryRevectorizationStartUnavailable
    return _MemoryRevectorizationStartSource(
        provider=evidence.provider,
        source=_MemoryRevectorizationSourceFingerprint(
            embedding_provider_id=evidence.embedding_provider_id,
            embedding_model_id=evidence.embedding_model_id,
            vector_space_digest=evidence.vector_space_digest,
        ),
        evidence=evidence,
    )


def _resolve_desired_target(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    expected_revision: str,
) -> _MemoryRevectorizationDesiredTarget:
    artifact = resolve_activated_plugin_settings_schema(
        home=app_home,
        plugin_source_roots=source_roots,
        plugin_id=provider.provider_plugin_id,
    )
    inspection = get_plugin_settings(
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
    app_home: Path,
    grant: ScopedPermissionGrant,
    target_scope: ModelEmbeddingAuthorityScope,
) -> None:
    try:
        records = read_scoped_permission_grant_snapshot(
            database_path(app_home),
            grants=(grant,),
        )
    except ScopedPermissionGrantReadError:
        raise _MemoryRevectorizationStartUnavailable from None
    if len(records) != 1 or not _active_grant_matches(
        records[0],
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


def _idempotency_scope(
    *,
    command_origin: str,
    authority_scope: str,
    provider_id: str,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=MEMORY_REVECTORIZATION_START_COMMAND,
        command_origin=command_origin,
        authority_scope=authority_scope,
        caller_plugin_id=None,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_provider_id=provider_id,
    )


def _start_request_digest(
    *,
    scope: CommandIdempotencyScope,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> str:
    return command_idempotency_request_digest(
        scope=scope,
        payload={
            "provider_id": binding.provider_id,
            "memory_scope_id": binding.payload["memory_scope"]["memory_scope_id"],
            "desired_settings_revision": binding.payload["desired_settings_revision"],
            "binding": {"schema_id": binding.schema_id, "digest": binding.digest},
            "authority_scope": {
                "schema_id": authority_scope.schema_id,
                "digest": authority_scope.digest,
            },
        },
    )


def _source_matches_target(
    *,
    source: _MemoryRevectorizationSourceFingerprint,
    target: ModelEmbeddingOperationBindingContext,
) -> bool:
    return (
        source.embedding_provider_id,
        source.embedding_model_id,
        source.vector_space_digest,
    ) == (
        target.provider_id,
        target.model_id,
        target.vector_space_digest,
    )


def _persist_start(
    prepared: _PreparedMemoryRevectorizationStart,
) -> _MemoryRevectorizationPersistenceResult:
    job: Job | None = None
    try:
        now_value = utc_now()
        now = _timestamp_string(now_value)
        expires_at = _timestamp_string(now_value + IDEMPOTENCY_TTL)
        with closing(connect_existing_database(database_path(prepared.app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            runtime_service = RuntimeService(
                runtime=runtime_store,
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            authorization_store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            try:
                with transactions.transaction() as transaction_scope:
                    _revalidate_settings_in_current_transaction(
                        store=SQLitePluginSettingsStore(connection),
                        desired_target=prepared.desired_target,
                    )
                    _revalidate_child_grant_in_current_transaction(
                        store=SQLiteScopedPermissionGrantStore(connection),
                        grant=prepared.child_grant,
                        target_scope=prepared.target_scope,
                    )
                    job = runtime_service.create_job_in_current_transaction(
                        scope=transaction_scope,
                        job_type=MEMORY_REVECTORIZE_JOB_TYPE,
                        payload=prepared.job_metadata.payload,
                        actor_id=prepared.actor_id,
                    )
                    reservation = _reserve_http_idempotency_in_current_transaction(
                        connection=connection,
                        prepared=prepared,
                        job=job,
                        now=now,
                        expires_at=expires_at,
                    )
                    if (
                        reservation is not None
                        and reservation.state is not CommandIdempotencyReservationState.RESERVED
                    ):
                        raise _MemoryRevectorizationIdempotencyReplay(reservation)
                    authorization = MemoryRevectorizeJobAuthorization.from_parts(
                        job_id=job.id,
                        job_metadata=prepared.job_metadata,
                        binding=prepared.binding,
                        authority_scope=prepared.authority_scope,
                    )
                    authorization_store.create(
                        authorization=authorization,
                        now=now,
                    )
                    if prepared.same_target:
                        job = runtime_service.transition_job_in_current_transaction(
                            scope=transaction_scope,
                            job_id=job.id,
                            state=JobState.RUNNING,
                            actor_id=prepared.actor_id,
                        )
                        authorization_store.transition(
                            job_id=job.id,
                            authorization_digest=authorization.digest,
                            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                            expected_acquisition_generation=0,
                            state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                            now=now,
                        )
                        job = runtime_service.transition_job_in_current_transaction(
                            scope=transaction_scope,
                            job_id=job.id,
                            state=JobState.COMPLETED,
                            actor_id=prepared.actor_id,
                        )
                    final_record = _complete_http_idempotency_in_current_transaction(
                        connection=connection,
                        prepared=prepared,
                        job=job,
                        now=now,
                    )
            except _MemoryRevectorizationIdempotencyReplay as replay:
                return _result_from_idempotency_replay(
                    runtime_store=runtime_store,
                    reservation=replay.reservation,
                )
        return _MemoryRevectorizationPersistenceResult(
            state="completed" if prepared.same_target else "queued",
            reason=ALREADY_ACTIVE_REASON if prepared.same_target else STARTED_REASON,
            job=job,
            idempotency_state=(
                CommandIdempotencyReservationState.RESERVED.value
                if prepared.idempotency_scope is not None
                else None
            ),
            idempotency_reason=(
                "idempotency key reserved." if prepared.idempotency_scope is not None else None
            ),
            idempotency_record_state=(
                final_record.state.value if final_record is not None else None
            ),
        )
    except _MemoryRevectorizationSettingsRevisionConflict:
        return _MemoryRevectorizationPersistenceResult(
            state="revision_conflict",
            reason=REVISION_CONFLICT_REASON,
            job=None,
        )
    except _MemoryRevectorizationTargetAuthorityDenied:
        return _MemoryRevectorizationPersistenceResult(
            state="authority_denied",
            reason=AUTHORITY_DENIED_REASON,
            job=None,
        )
    except TransactionOutcomeUnknownError:
        return _MemoryRevectorizationPersistenceResult(
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
            job=job,
        )
    except DATABASE_OPERATION_ERRORS as exc:
        if _ONE_LIVE_BUILD_CONSTRAINT in str(exc):
            return _MemoryRevectorizationPersistenceResult(
                state="conflict",
                reason=LIVE_BUILD_CONFLICT_REASON,
                job=None,
            )
        return _MemoryRevectorizationPersistenceResult(
            state="unavailable",
            reason=UNAVAILABLE_REASON,
            job=None,
        )
    except Exception:
        return _MemoryRevectorizationPersistenceResult(
            state="unavailable",
            reason=UNAVAILABLE_REASON,
            job=None,
        )


def _revalidate_settings_in_current_transaction(
    *,
    store: SQLitePluginSettingsStore,
    desired_target: _MemoryRevectorizationDesiredTarget,
) -> None:
    try:
        current = store.get(plugin_id=desired_target.settings_snapshot.plugin_id)
    except PluginSettingsStorageError:
        raise _MemoryRevectorizationStartUnavailable from None
    expected = desired_target.settings_snapshot
    if current is None or current.revision != expected.revision:
        raise _MemoryRevectorizationSettingsRevisionConflict
    if (
        current.plugin_id != expected.plugin_id
        or current.plugin_version != expected.plugin_version
        or current.manifest_digest != expected.manifest_digest
        or current.settings != expected.settings
    ):
        raise _MemoryRevectorizationStartUnavailable


def _revalidate_child_grant_in_current_transaction(
    *,
    store: SQLiteScopedPermissionGrantStore,
    grant: ScopedPermissionGrant,
    target_scope: ModelEmbeddingAuthorityScope,
) -> None:
    record = store.get(
        caller_plugin_id=grant.caller_plugin_id,
        capability_name=grant.capability_name,
        risk_class=grant.risk_class,
        authority_scope_schema_id=grant.authority_scope_schema_id,
        authority_scope_digest=grant.authority_scope_digest,
    )
    if not _active_grant_matches(record, grant=grant, target_scope=target_scope):
        raise _MemoryRevectorizationTargetAuthorityDenied


def _reserve_http_idempotency_in_current_transaction(
    *,
    connection: Any,
    prepared: _PreparedMemoryRevectorizationStart,
    job: Job,
    now: str,
    expires_at: str,
) -> CommandIdempotencyReservationResult | None:
    if prepared.idempotency_scope is None:
        if prepared.idempotency_key is not None:
            raise _MemoryRevectorizationStartUnavailable
        return None
    if prepared.idempotency_key is None:
        raise _MemoryRevectorizationStartUnavailable
    return SQLiteCommandIdempotencyRegistry(connection).reserve(
        scope=prepared.idempotency_scope,
        idempotency_key=prepared.idempotency_key,
        request_digest=prepared.job_metadata.payload["idempotency_request_digest"],
        selected_provider_id=prepared.binding.provider_id,
        invocation_id=job.id,
        now=now,
        expires_at=expires_at,
    )


def _complete_http_idempotency_in_current_transaction(
    *,
    connection: Any,
    prepared: _PreparedMemoryRevectorizationStart,
    job: Job,
    now: str,
) -> CommandIdempotencyRecord | None:
    if prepared.idempotency_scope is None:
        return None
    if prepared.idempotency_key is None:
        raise _MemoryRevectorizationStartUnavailable
    return SQLiteCommandIdempotencyRegistry(connection).complete(
        scope=prepared.idempotency_scope,
        idempotency_key=prepared.idempotency_key,
        selected_provider_id=prepared.binding.provider_id,
        invocation_id=job.id,
        trace_event_id=None,
        trace_event_sequence=None,
        now=now,
    )


def _result_from_idempotency_replay(
    *,
    runtime_store: SQLiteRuntimeStore,
    reservation: CommandIdempotencyReservationResult,
) -> _MemoryRevectorizationPersistenceResult:
    record = reservation.record
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        return _MemoryRevectorizationPersistenceResult(
            state="idempotency_conflict",
            reason=IDEMPOTENCY_CONFLICT_REASON,
            job=None,
            idempotency_state=reservation.state.value,
            idempotency_reason=reservation.reason,
            idempotency_record_state=(record.state.value if record is not None else None),
        )
    job = None
    if record is not None and record.invocation_id is not None:
        candidate = runtime_store.get_job(record.invocation_id)
        if candidate is not None and candidate.job_type == MEMORY_REVECTORIZE_JOB_TYPE:
            job = candidate
    return _MemoryRevectorizationPersistenceResult(
        state=reservation.state.value,
        reason=reservation.reason,
        job=job,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=(record.state.value if record is not None else None),
    )


def _validate_http_inputs(
    *,
    command_origin: str,
    verified_authority_scope: str | None,
    idempotency_key: str | None,
) -> tuple[str | None, str | None]:
    if command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if verified_authority_scope is not None or idempotency_key is not None:
            raise ValueError
        return None, None
    if command_origin != LOCAL_HTTP_COMMAND_ORIGIN:
        raise ValueError
    scope = _require_bounded_text(verified_authority_scope, maximum_utf8_bytes=255)
    if idempotency_key is None:
        raise ValueError
    return scope, validate_idempotency_key(idempotency_key)


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if not roots:
        raise ValueError
    return roots


def _require_identifier(value: Any) -> str:
    return _require_bounded_text(value, maximum_utf8_bytes=255)


def _require_bounded_text(value: Any, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    try:
        if len(value.encode("utf-8")) > maximum_utf8_bytes:
            raise ValueError
    except UnicodeEncodeError:
        raise ValueError from None
    return value


def _safe_output_text(value: Any) -> str:
    try:
        return _require_bounded_text(value, maximum_utf8_bytes=255)
    except ValueError:
        return "invalid"


def _timestamp_string(value: datetime) -> str:
    if type(value) is not datetime:
        raise ValueError
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _result(
    *,
    app_home: Path | None,
    command_origin: str,
    provider_id: str,
    memory_scope_id: str,
    expected_revision: str,
    state: str,
    reason: str,
    job: Job | None = None,
    idempotency_state: str | None = None,
    idempotency_reason: str | None = None,
    idempotency_record_state: str | None = None,
) -> MemoryRevectorizationStartResult:
    return MemoryRevectorizationStartResult(
        app_home=app_home,
        command_name=MEMORY_REVECTORIZATION_START_COMMAND,
        command_origin=command_origin,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_provider_id=provider_id,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=expected_revision,
        result_state=state,
        result_reason=reason,
        job_id=job.id if job is not None else None,
        job_state=job.state.value if job is not None else None,
        idempotency_state=idempotency_state,
        idempotency_reason=idempotency_reason,
        idempotency_record_state=idempotency_record_state,
    )
