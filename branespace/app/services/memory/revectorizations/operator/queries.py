from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from uuid import UUID

from branespace.app.services.extensions.runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ResolvedConnectionType,
    resolve_activated_connection_type,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    RuntimeValidationError,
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
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
)
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)

from .dtos import (
    _TARGET_INSPECTION_UNAVAILABLE_REASON,
    MemoryRevectorizationStatusResult,
    _EligibleMemoryRevectorizationEmbeddingTarget,
    _MemoryRevectorizationTargetInspectionUnavailable,
    _require_identifier,
    _require_sha256_digest,
)

__all__ = ("get_memory_revectorization_status", "project_memory_revectorization_status")

_STATUS_FOUND_REASON = "Memory revectorization status found."
_STATUS_NOT_FOUND_REASON = "Memory revectorization Job not found."
_STATUS_INPUT_INVALID_REASON = "Memory revectorization status input is invalid."
_STATUS_UNAVAILABLE_REASON = "Memory revectorization status is unavailable."
_LIVE_JOB_STATES = frozenset((JobState.QUEUED, JobState.RUNNING))
_TERMINAL_JOB_STATES = frozenset((JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED))
_LIVE_AUTHORIZATION_STATES = frozenset(
    (
        MemoryRevectorizeJobAuthorizationState.ACTIVE,
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
    )
)


def get_memory_revectorization_status(
    *,
    app_home: Path | None,
    job_id: str,
) -> MemoryRevectorizationStatusResult:
    """Read one exact durable revectorization Job without invoking a plugin.

    The projection is deliberately narrower than generic Job inspection. Any
    missing, corrupt, or impossible Memory authorization evidence fails closed
    without exposing the persisted payload or its sealing digests.
    """

    try:
        exact_job_id = _require_canonical_job_id(job_id)
        if app_home is not None and not isinstance(app_home, Path):
            raise ValueError
    except TypeError, ValueError:
        return MemoryRevectorizationStatusResult(
            result_state="input_invalid",
            result_reason=_STATUS_INPUT_INVALID_REASON,
        )

    try:
        exact_home = resolve_home(app_home)
        path = database_path(exact_home)
        if not path.is_file():
            raise OSError
        with closing(connect_readonly_database(path)) as connection:
            job = SQLiteRuntimeStore(connection).get_job(exact_job_id)
            if job is None or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE:
                return MemoryRevectorizationStatusResult(
                    result_state="not_found",
                    result_reason=_STATUS_NOT_FOUND_REASON,
                    job_id=exact_job_id,
                )
            authorization_record = SQLiteMemoryRevectorizeJobAuthorizationStore(connection).get(
                exact_job_id
            )
            return project_memory_revectorization_status(job, authorization_record)

    except (
        MemoryRevectorizationValidationError,
        OSError,
        RuntimeValidationError,
        TypeError,
        ValueError,
    ):
        return MemoryRevectorizationStatusResult(
            result_state="unavailable",
            result_reason=_STATUS_UNAVAILABLE_REASON,
            job_id=exact_job_id,
        )
    except Exception:
        return MemoryRevectorizationStatusResult(
            result_state="unavailable",
            result_reason=_STATUS_UNAVAILABLE_REASON,
            job_id=exact_job_id,
        )


def project_memory_revectorization_status(
    job: Job,
    authorization_record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> MemoryRevectorizationStatusResult:
    """Project exact owner evidence supplied by a caller's coherent read snapshot."""
    metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
    _require_exact_status_evidence(
        job=job, metadata=metadata, authorization_record=authorization_record
    )
    if authorization_record is None:
        raise ValueError("Memory authorization evidence is unavailable.")
    payload = metadata.payload
    target = payload["target_embedding"]
    return MemoryRevectorizationStatusResult(
        result_state="found",
        result_reason=_STATUS_FOUND_REASON,
        job_id=job.id,
        job_type=job.job_type,
        job_state=job.state.value,
        memory_provider_id=payload["provider"]["provider_id"],
        memory_provider_plugin_id=payload["provider"]["provider_plugin_id"],
        memory_scope_id=payload["memory_scope"]["memory_scope_id"],
        desired_settings_revision=payload["desired_settings_revision"],
        target_embedding_provider_id=target["provider"]["provider_id"],
        target_embedding_model_id=target["model"]["model_id"],
        target_vector_space_digest=target["vector_space"]["digest"],
        authorization_state=authorization_record.state.value,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _require_exact_status_evidence(
    *,
    job: Job,
    metadata: MemoryRevectorizeJobMetadata,
    authorization_record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> None:
    if (
        type(job) is not Job
        or type(metadata) is not MemoryRevectorizeJobMetadata
        or type(authorization_record) is not MemoryRevectorizeJobAuthorizationRecord
    ):
        raise MemoryRevectorizationValidationError(
            "Memory revectorization status evidence is unavailable."
        )
    authorization = MemoryRevectorizeJobAuthorization.from_payload(
        authorization_record.authorization.payload
    )
    if (
        job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or metadata.payload != job.payload
        or job.id != authorization_record.job_id
        or authorization.job_id != job.id
        or authorization.payload != authorization_record.authorization.payload
        or authorization.digest != authorization_record.authorization_digest
        or metadata.digest != authorization.payload["job_metadata_digest"]
    ):
        raise MemoryRevectorizationValidationError(
            "Memory revectorization status evidence does not match."
        )
    for field_name in (
        "job_type",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    ):
        if authorization.payload[field_name] != metadata.payload[field_name]:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization status evidence does not match."
            )

    if job.state in _LIVE_JOB_STATES:
        if authorization_record.state not in _LIVE_AUTHORIZATION_STATES:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization status lifecycle is inconsistent."
            )
        return
    if job.state in _TERMINAL_JOB_STATES and authorization_record.state is (
        MemoryRevectorizeJobAuthorizationState.INVALIDATED
    ):
        return
    raise MemoryRevectorizationValidationError(
        "Memory revectorization status lifecycle is inconsistent."
    )


def _require_canonical_job_id(value: object) -> str:
    if type(value) is not str:
        raise ValueError
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise ValueError from None
    if str(parsed) != value:
        raise ValueError
    return value


def _inspect_memory_revectorization_target_eligibility(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_id: str,
    model_id: str,
) -> _EligibleMemoryRevectorizationEmbeddingTarget:
    """Inspect one exact activated embedding target without resolving credentials.

    This gate intentionally stops before ``model.provider_options.v1``. Its
    callable-free result supplies the selector and authority identity to the
    later exact model-embedding binding resolver; it is not a general target listing or
    a general provider-inspection surface.
    """

    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget | None = None
    try:
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_model_id = _require_identifier("model_id", model_id)
        source_roots = _snapshot_source_roots(plugin_source_roots)
        provider = _exact_embedding_provider(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        authority = _exact_embedding_authority(
            runtime_snapshot,
            provider=provider,
        )
        connection_type_id = authority.connection_type_id
        if connection_type_id is None:
            raise ValueError
        resolved_connection_type = resolve_activated_connection_type(
            home,
            source_roots,
            connection_type_id,
        )
        connection_type_digest = _require_provider_connection(
            resolved_connection_type,
            provider=provider,
            connection_type_id=connection_type_id,
        )
        eligibility = _EligibleMemoryRevectorizationEmbeddingTarget(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            model_id=normalized_model_id,
            capability_name=provider.capability_name,
            risk_class=provider.risk_class.value,
            provider_class=authority.provider_class,
            data_egress_class=authority.data_egress_class,
            connection_type_id=connection_type_id,
            connection_type_digest=connection_type_digest,
        )
    except Exception:
        pass
    if eligibility is None:
        raise _MemoryRevectorizationTargetInspectionUnavailable(
            _TARGET_INSPECTION_UNAVAILABLE_REASON
        ) from None
    return eligibility


def _exact_embedding_provider(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ValueError
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=None,
        )
        is not None
    ):
        raise ValueError
    registry = runtime_snapshot.active_capabilities
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise ValueError
    matches = tuple(
        candidate for candidate in registry.descriptors() if candidate.provider_id == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise ValueError
    provider = matches[0]
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
    if (
        provider != exact
        or provider.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS
        or runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=provider.provider_plugin_id,
        )
        is not None
    ):
        raise ValueError
    return exact


def _exact_embedding_authority(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
) -> ModelEmbeddingProviderAuthorityDescriptor:
    authorities = runtime_snapshot.model_embedding_authorities
    if type(authorities) is not tuple or any(
        type(candidate) is not ModelEmbeddingProviderAuthorityDescriptor
        for candidate in authorities
    ):
        raise ValueError
    matches = tuple(
        candidate
        for candidate in authorities
        if candidate.provider_id == provider.provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
    )
    if len(matches) != 1:
        raise ValueError
    authority = matches[0]
    exact = ModelEmbeddingProviderAuthorityDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if (
        authority != exact
        or authority.provider_class not in MODEL_INFER_PROVIDER_CLASSES
        or authority.data_egress_class not in MODEL_INFER_DATA_EGRESS_CLASSES
        or authority.connection_type_id is None
    ):
        raise ValueError
    return exact


def _require_provider_connection(
    resolved: ResolvedConnectionType,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    connection_type_id: str,
) -> str:
    if (
        type(resolved) is not ResolvedConnectionType
        or type(resolved.plugin_id) is not str
        or resolved.plugin_id != provider.provider_plugin_id
        or type(resolved.connection_type_id) is not str
        or resolved.connection_type_id != connection_type_id
        or not isinstance(resolved.settings_schema, Mapping)
        or type(resolved.required_secret_names) is not frozenset
        or type(resolved.allowed_secret_names) is not frozenset
        or not resolved.required_secret_names.issubset(resolved.allowed_secret_names)
    ):
        raise ValueError
    return _require_sha256_digest(resolved.digest)


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if not roots:
        raise ValueError
    return roots
