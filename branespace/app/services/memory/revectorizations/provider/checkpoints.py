from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsModelSelector,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    revalidate_memory_revectorize_authority_scope,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
    revalidate_memory_revectorize_job_authorization,
    revalidate_memory_revectorize_job_metadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from ..execution.reacquisition import _MemoryRevectorizationReacquiredProviderAttempt
from ..operator.dtos import _EligibleMemoryRevectorizationEmbeddingTarget
from ..operator.queries import _inspect_memory_revectorization_target_eligibility
from ..operator.target_admission import (
    _child_grant,
    _require_active_child_grant,
    _target_scope_from_binding,
)
from .context import (
    _MemoryRevectorizationContextCheckpoint,
    _MemoryRevectorizationProviderContextPhase,
)

__all__: tuple[str, ...] = ()

_CHECKPOINT_UNAVAILABLE_REASON = "Memory revectorization checkpoint unavailable."
_LIVE_AUTHORIZATION_STATES = frozenset(
    (
        MemoryRevectorizeJobAuthorizationState.ACTIVE,
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
    )
)


class _MemoryRevectorizationCheckpointUnavailable(RuntimeError):
    """Fixed host-only failure for a lost Job, settings, or target fence."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _checkpoint_memory_revectorization_provider_attempt(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
) -> _MemoryRevectorizationContextCheckpoint:
    """Read one exact current Job fence for an already reacquired context."""

    try:
        exact_home, source_roots, exact_attempt = _require_attempt_host(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            attempt=attempt,
        )
        runtime = exact_attempt.prepared_database._mounted_runtime.loading_result
        publication = runtime._publication_metadata
        provider = runtime_storage_provider(exact_home, runtime)
        with (
            provider.phase_session(expected_history=publication.history) as owner,
            owner.admitted_readback_transaction() as (session, _, history),
        ):
            if history != publication.history:
                raise ValueError
            job = session.runtime.get_job(exact_attempt.acquisition.job.id)
            record = session.memory_authorizations.get(exact_attempt.acquisition.job.id)
            _require_exact_current_job_authorization(
                attempt=exact_attempt,
                job=job,
                record=record,
            )
            if record is None:
                raise ValueError
            if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                _require_current_active_settings(
                    session=session,
                    app_home=exact_home,
                    source_roots=source_roots,
                    attempt=exact_attempt,
                )
            checkpoint = _checkpoint_from_current_record(
                attempt=exact_attempt,
                record=record,
            )
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Memory checkpoint cleanup is unconfirmed.")
        if (
            runtime._publication_metadata is not publication
            or runtime_storage_provider(exact_home, runtime) is not provider
        ):
            raise ValueError
    except TransactionOutcomeUnknownError:
        raise
    except _MemoryRevectorizationCheckpointUnavailable:
        raise
    except Exception:
        raise _unavailable() from None
    return checkpoint


def _reserve_memory_revectorization_cutover(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    clock: Callable[[], datetime] = _utc_now,
) -> _MemoryRevectorizationContextCheckpoint:
    """Revalidate only the sealed target, then reserve one exact cutover fence."""

    try:
        exact_home, source_roots, exact_attempt = _require_attempt_host(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            attempt=attempt,
            mounted_runtime=mounted_runtime,
        )
        if exact_attempt.phase not in (
            _MemoryRevectorizationProviderContextPhase.BUILD,
            _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
        ):
            raise ValueError

        if exact_attempt.phase is _MemoryRevectorizationProviderContextPhase.BUILD:
            preflight = _checkpoint_memory_revectorization_provider_attempt(
                app_home=exact_home,
                plugin_source_roots=source_roots,
                attempt=exact_attempt,
            )
            if preflight.authorization_state is not (MemoryRevectorizeJobAuthorizationState.ACTIVE):
                raise ValueError

        # Provider-owned target inspection, binding, and grant reads must end
        # before the Core lifecycle transaction begins.
        _require_current_target(
            app_home=exact_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            attempt=exact_attempt,
        )
        now = _timestamp_string(clock())

        provider = runtime_storage_provider(
            exact_home, exact_attempt.prepared_database._mounted_runtime.loading_result
        )
        with provider.session() as session:
            transactions = session
            runtime_store = session.runtime
            authorization_store = session.memory_authorizations
            with transactions.transaction():
                job = runtime_store.get_job(exact_attempt.acquisition.job.id)
                record = authorization_store.get(exact_attempt.acquisition.job.id)
                _require_exact_current_job_authorization(
                    attempt=exact_attempt,
                    job=job,
                    record=record,
                )
                if record is None:
                    raise ValueError

                if exact_attempt.phase is _MemoryRevectorizationProviderContextPhase.BUILD:
                    if record.state is not MemoryRevectorizeJobAuthorizationState.ACTIVE:
                        raise ValueError
                    _require_current_active_settings(
                        session=session,
                        app_home=exact_home,
                        source_roots=source_roots,
                        attempt=exact_attempt,
                    )
                    record = authorization_store.reserve_cutover(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_acquisition_generation=(
                            exact_attempt.acquisition.acquisition_generation
                        ),
                        now=now,
                    )
                    _require_exact_reserved_record(
                        attempt=exact_attempt,
                        record=record,
                    )
                elif record.state is not (MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED):
                    raise ValueError

                checkpoint = _checkpoint_from_current_record(
                    attempt=exact_attempt,
                    record=record,
                )
    except TransactionOutcomeUnknownError:
        raise
    except _MemoryRevectorizationCheckpointUnavailable:
        raise
    except Exception:
        raise _unavailable() from None
    return checkpoint


def _require_attempt_host(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    mounted_runtime: MountedPluginRuntime | None = None,
) -> tuple[Path, tuple[Path, ...], _MemoryRevectorizationReacquiredProviderAttempt]:
    if not isinstance(app_home, Path) or isinstance(
        plugin_source_roots,
        str | bytes | Path,
    ):
        raise ValueError
    exact_home = resolve_home(app_home)
    source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
    if not source_roots or type(attempt) is not _MemoryRevectorizationReacquiredProviderAttempt:
        raise ValueError
    attempt.__post_init__()
    prepared = attempt.prepared_database
    if prepared._app_home != exact_home or prepared._plugin_source_roots != source_roots:
        raise ValueError
    if mounted_runtime is not None and (
        type(mounted_runtime) is not MountedPluginRuntime
        or prepared._mounted_runtime is not mounted_runtime
        or not mounted_runtime._matches_host_identity(
            app_home=exact_home,
            source_roots=source_roots,
        )
    ):
        raise ValueError
    return exact_home, source_roots, attempt


def _require_exact_current_job_authorization(
    *,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    job: Job | None,
    record: MemoryRevectorizeJobAuthorizationRecord | None,
) -> None:
    acquisition = attempt.acquisition
    acquired_record = acquisition.authorization_record
    if (
        type(job) is not Job
        or job != acquisition.job
        or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state is not JobState.RUNNING
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.job_id != job.id
        or record.authorization_digest != acquired_record.authorization_digest
        or record.authorization.payload != acquired_record.authorization.payload
        or record.acquisition_generation != acquisition.acquisition_generation
        or record.created_at != acquired_record.created_at
        or record.last_acquired_at != acquired_record.last_acquired_at
        or record.state not in _LIVE_AUTHORIZATION_STATES
        or record.state not in _allowed_current_states(acquired_record.state)
    ):
        raise ValueError

    metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
    authorization = MemoryRevectorizeJobAuthorization.from_payload(record.authorization.payload)
    if (
        metadata.payload != acquisition.metadata.payload
        or metadata.digest != acquisition.metadata.digest
        or authorization.job_id != job.id
        or authorization.digest != record.authorization_digest
        or attempt.binding.digest != acquisition.binding.digest
        or attempt.authority_scope.digest != acquisition.authority_scope.digest
    ):
        raise ValueError
    revalidate_memory_revectorize_authority_scope(
        attempt.authority_scope,
        binding=attempt.binding,
    )
    revalidate_memory_revectorize_job_metadata(
        metadata,
        binding=attempt.binding,
        authority_scope=attempt.authority_scope,
    )
    revalidate_memory_revectorize_job_authorization(
        authorization,
        job_metadata=metadata,
        binding=attempt.binding,
        authority_scope=attempt.authority_scope,
    )


def _allowed_current_states(
    acquired: MemoryRevectorizeJobAuthorizationState,
) -> frozenset[MemoryRevectorizeJobAuthorizationState]:
    return {
        MemoryRevectorizeJobAuthorizationState.ACTIVE: _LIVE_AUTHORIZATION_STATES,
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: frozenset(
            (MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,)
        ),
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED: frozenset(
            (MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,)
        ),
    }.get(acquired, frozenset())


def _require_current_active_settings(
    *,
    session: ConversationStorageSession,
    app_home: Path,
    source_roots: tuple[Path, ...],
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
) -> None:
    session.require_coherent_read()
    provider_database_binding = attempt.prepared_database.binding
    artifact = session.settings_schema_reader(
        resolver=_settings_schema_activation_resolver(
            plugin_source_roots=source_roots,
            plugin_id=attempt.binding.provider_plugin_id,
        ),
    )()
    snapshot = session.settings.get(plugin_id=attempt.binding.provider_plugin_id)
    if (
        type(artifact) is not PluginSettingsSchemaArtifact
        or type(snapshot) is not PluginSettingsSnapshot
        or artifact.plugin_id != attempt.binding.provider_plugin_id
        or artifact.plugin_version != provider_database_binding.plugin_version
        or artifact.manifest_digest != provider_database_binding.activated_manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
        or snapshot.revision != attempt.desired_embedding_settings_revision
    ):
        raise ValueError
    document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if (
        len(selectors) != 1
        or type(selectors[0]) is not PluginSettingsModelSelector
        or selectors[0].provider_id != attempt.target_embedding_binding.provider_id
        or selectors[0].model_id != attempt.target_embedding_binding.model_id
    ):
        raise ValueError


def _require_current_target(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
) -> None:
    expected_binding = attempt.target_embedding_binding
    eligibility = _inspect_memory_revectorization_target_eligibility(
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=mounted_runtime.loading_result,
        provider_id=expected_binding.provider_id,
        model_id=expected_binding.model_id,
    )
    _require_eligibility_matches_attempt(
        eligibility=eligibility,
        attempt=attempt,
    )
    current_binding = resolve_model_embedding_operation_binding(
        storage_provider=runtime_storage_provider(app_home, mounted_runtime.loading_result),
        home=app_home,
        plugin_source_roots=source_roots,
        runtime_snapshot=mounted_runtime.loading_result,
        caller_plugin_id=attempt.binding.provider_plugin_id,
        provider_id=eligibility.provider_id,
        model_id=eligibility.model_id,
    )
    if (
        type(current_binding) is not ModelEmbeddingOperationBindingContext
        or current_binding != expected_binding
        or current_binding.payload != expected_binding.payload
        or current_binding.digest != expected_binding.digest
        or current_binding.vector_space.payload != attempt.target_vector_space.payload
        or current_binding.vector_space_digest != attempt.target_vector_space.digest
    ):
        raise ValueError
    current_scope = _target_scope_from_binding(current_binding)
    if (
        current_scope != attempt.target_embedding_authority_scope
        or current_scope.payload != attempt.target_embedding_authority_scope.payload
        or current_scope.digest != attempt.target_embedding_authority_scope.digest
    ):
        raise ValueError
    current_grant = _child_grant(
        caller_plugin_id=attempt.binding.provider_plugin_id,
        target_scope=current_scope,
    )
    if current_grant != attempt.child_grant:
        raise ValueError
    _require_active_child_grant(
        storage_provider=runtime_storage_provider(app_home, mounted_runtime.loading_result),
        app_home=app_home,
        grant=current_grant,
        target_scope=current_scope,
    )


def _require_eligibility_matches_attempt(
    *,
    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
) -> None:
    target = attempt.target_embedding_binding
    connection = attempt.binding.payload["target_embedding"]["connection"]
    if (
        type(eligibility) is not _EligibleMemoryRevectorizationEmbeddingTarget
        or eligibility.provider_id != target.provider_id
        or eligibility.provider_plugin_id != target.provider_plugin_id
        or eligibility.model_id != target.model_id
        or eligibility.capability_name != target.capability_name
        or eligibility.risk_class != target.risk_class
        or eligibility.provider_class != target.provider_class
        or eligibility.data_egress_class != target.data_egress_class
        or eligibility.connection_type_id != target.connection_type_id
        or eligibility.connection_type_id != connection["connection_type_id"]
        or eligibility.connection_type_digest != connection["connection_type_digest"]
    ):
        raise ValueError


def _require_exact_reserved_record(
    *,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    record: MemoryRevectorizeJobAuthorizationRecord,
) -> None:
    acquired = attempt.acquisition.authorization_record
    if (
        type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.job_id != acquired.job_id
        or record.authorization_digest != acquired.authorization_digest
        or record.authorization.payload != acquired.authorization.payload
        or record.acquisition_generation != attempt.acquisition.acquisition_generation
        or record.created_at != acquired.created_at
        or record.last_acquired_at != acquired.last_acquired_at
        or record.state is not MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        or record.cutover_reserved_at is None
    ):
        raise ValueError


def _checkpoint_from_current_record(
    *,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    record: MemoryRevectorizeJobAuthorizationRecord,
) -> _MemoryRevectorizationContextCheckpoint:
    return _MemoryRevectorizationContextCheckpoint(
        job_id=record.job_id,
        job_authorization_digest=record.authorization_digest,
        acquisition_generation=record.acquisition_generation,
        memory_scope_id=record.memory_scope_id,
        operation_binding_digest=attempt.binding.digest,
        desired_embedding_settings_revision=attempt.desired_embedding_settings_revision,
        target_vector_space_digest=attempt.target_vector_space.digest,
        authorization_state=record.state,
    )


def _timestamp_string(value: object) -> str:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _unavailable() -> _MemoryRevectorizationCheckpointUnavailable:
    return _MemoryRevectorizationCheckpointUnavailable(_CHECKPOINT_UNAVAILABLE_REASON)
