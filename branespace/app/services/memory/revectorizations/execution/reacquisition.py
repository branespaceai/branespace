from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, RLock
from typing import Any

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.provider_registration_views import (
    rematerialize_provider_handler_reference,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.profile_participant_admission import (
    _MemoryRevectorizationProviderContextPinEvidence,
    _read_memory_revectorization_provider_context_pin_evidence,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _CurrentMemoryProviderDatabaseEvidence,
    _prepare_memory_provider_database,
    _PreparedMemoryProviderDatabase,
    _resolve_current_memory_provider_database_evidence,
    _revalidate_prepared_memory_provider_database,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _PresealedModelEmbeddingChild,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationProviderContextPinReadPurpose,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MemoryRevectorizeResponse,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
    revalidate_memory_revectorize_authority_scope,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    revalidate_memory_revectorize_job_authorization,
    revalidate_memory_revectorize_job_metadata,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_DOCUMENT_PURPOSE
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)

from ..operator.dtos import _EligibleMemoryRevectorizationEmbeddingTarget
from ..operator.queries import _inspect_memory_revectorization_target_eligibility
from ..operator.target_admission import (
    _child_grant,
    _require_active_child_grant,
    _require_target_binding_matches_eligibility,
    _resolve_desired_target,
    _target_scope_from_binding,
)
from ..provider.context import (
    _MemoryRevectorizationActiveGenerationRole,
    _MemoryRevectorizationProviderContextPhase,
    _MemoryRevectorizationTargetVectorSpace,
    _MemoryRevectorizationVectorSpaceIdentity,
)
from .acquisition import (
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
)

__all__: tuple[str, ...] = ()

_REACQUISITION_UNAVAILABLE_REASON = "Memory revectorization reacquisition unavailable."


class _MemoryRevectorizationReacquisitionUnavailable(RuntimeError):
    """Fixed host-only failure for an unavailable acquired provider context."""


class _MemoryRevectorizationProviderContextPinClaim:
    """One-shot owner transferring the retained volatile pin to one context."""

    __slots__ = ("__lock", "__pin")

    def __init__(self, pin: _VolatileMemoryActiveGenerationPin) -> None:
        if type(pin) is not _VolatileMemoryActiveGenerationPin:
            raise _unavailable()
        self.__lock = RLock()
        self.__pin: _VolatileMemoryActiveGenerationPin | None = pin

    def _claim(self) -> _VolatileMemoryActiveGenerationPin:
        with self.__lock:
            pin = self.__pin
            if type(pin) is not _VolatileMemoryActiveGenerationPin:
                raise _unavailable()
            self.__pin = None
            return pin

    def _revoke(self) -> None:
        with self.__lock:
            pin = self.__pin
            self.__pin = None
        if type(pin) is _VolatileMemoryActiveGenerationPin:
            pin._revoke()

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context pin claim>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationHandlerCertificate:
    """Exact handler identity that a runner must reacquire before invocation."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    _prepared_database: _PreparedMemoryProviderDatabase = field(
        repr=False,
        compare=False,
    )
    _handler: ProviderHandlerReference = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            if (
                type(self._prepared_database) is not _PreparedMemoryProviderDatabase
                or type(self._handler) is not ProviderHandlerReference
                or self.capability_name != MEMORY_REVECTORIZE_CAPABILITY_NAME
                or (
                    self.provider_id,
                    self.provider_plugin_id,
                    self.capability_name,
                )
                != (
                    self._prepared_database.binding.provider_id,
                    self._prepared_database.binding.provider_plugin_id,
                    self._prepared_database.binding.capability_name,
                )
                or (
                    self.provider_id,
                    self.provider_plugin_id,
                    self.capability_name,
                )
                != (
                    self._handler.provider_id,
                    self._handler.provider_plugin_id,
                    self._handler.capability_name,
                )
                or not self._handler.accepts_context
            ):
                raise ValueError
        except Exception:
            raise _unavailable() from None

    def _invoke_certified(
        self,
        *,
        database_operation: MemoryProviderDatabaseOperation,
        request: object,
        provider_context: object,
        on_handler_return: Callable[[], None],
    ) -> Any:
        """Recertify and invoke once under the exact private-DB runtime fence."""

        if (
            type(database_operation) is not MemoryProviderDatabaseOperation
            or not callable(on_handler_return)
            or inspect.iscoroutinefunction(on_handler_return)
            or inspect.isgeneratorfunction(on_handler_return)
            or inspect.isasyncgenfunction(on_handler_return)
        ):
            raise _unavailable() from None
        handler_started = False

        def recertify_and_invoke() -> Any:
            nonlocal handler_started
            try:
                _require_synchronous_handler_thread()
                _revalidate_prepared_memory_provider_database(self._prepared_database)
                mounted_runtime = self._prepared_database._mounted_runtime
                if type(mounted_runtime) is not MountedPluginRuntime:
                    raise ValueError
                current = _exact_memory_revectorization_handler(
                    mounted_runtime.loading_result,
                    provider_id=self.provider_id,
                    provider_plugin_id=self.provider_plugin_id,
                )
                if current != self._handler or object.__getattribute__(
                    current, "handler"
                ) is not object.__getattribute__(self._handler, "handler"):
                    raise ValueError
                handler = object.__getattribute__(current, "handler")
            except Exception:
                raise _unavailable() from None
            handler_started = True
            try:
                result = handler(request, provider_context)
            finally:
                # Revoke every provider-context facade before the mounted-runtime
                # fence can be released, including when the handler raises.
                on_handler_return()
            if _is_escaped_handler_result(result):
                _close_escaped_handler_result(result)
                raise _unavailable() from None
            if type(result) is MemoryRevectorizeResponse:
                return MemoryRevectorizeResponse.from_payload(result.payload)
            return MemoryRevectorizeResponse.from_payload(result)

        try:
            return database_operation._run_host_work_while_runtime_active(
                prepared=self._prepared_database,
                work=recertify_and_invoke,
            )
        except MemoryProviderDatabaseFacetUnavailable:
            if handler_started:
                raise
            raise _unavailable() from None

    def __repr__(self) -> str:
        return "<Memory revectorization handler certificate>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationReacquiredProviderAttempt:
    """Complete current evidence for one exact acquired provider context."""

    acquisition: _MemoryRevectorizationJobAcquisition = field(repr=False)
    phase: _MemoryRevectorizationProviderContextPhase
    active_generation_role: _MemoryRevectorizationActiveGenerationRole
    binding: MemoryRevectorizeBinding = field(repr=False)
    authority_scope: MemoryRevectorizeAuthorityScope = field(repr=False)
    target_embedding_binding: ModelEmbeddingOperationBindingContext = field(repr=False)
    target_embedding_authority_scope: ModelEmbeddingAuthorityScope = field(repr=False)
    child_grant: ScopedPermissionGrant = field(repr=False)
    source_vector_space: _MemoryRevectorizationVectorSpaceIdentity = field(repr=False)
    target_vector_space: _MemoryRevectorizationTargetVectorSpace = field(repr=False)
    desired_embedding_settings_revision: str
    document_embedding_child: _PresealedModelEmbeddingChild | None = field(repr=False)
    _prepared_database: _PreparedMemoryProviderDatabase = field(
        repr=False,
        compare=False,
    )
    _handler_certificate: _MemoryRevectorizationHandlerCertificate = field(
        repr=False,
        compare=False,
    )
    _pin_claim: _MemoryRevectorizationProviderContextPinClaim = field(
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        try:
            expected_role = {
                _MemoryRevectorizationProviderContextPhase.BUILD: (
                    _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                ),
                _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
                    _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                ),
                _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
                    _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                ),
                _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
                    _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
                ),
            }.get(self.phase)
            if (
                type(self.acquisition) is not _MemoryRevectorizationJobAcquisition
                or type(self.phase) is not _MemoryRevectorizationProviderContextPhase
                or type(self.active_generation_role)
                is not _MemoryRevectorizationActiveGenerationRole
                or expected_role is not self.active_generation_role
                or type(self.binding) is not MemoryRevectorizeBinding
                or type(self.authority_scope) is not MemoryRevectorizeAuthorityScope
                or type(self.target_embedding_binding) is not ModelEmbeddingOperationBindingContext
                or type(self.target_embedding_authority_scope) is not ModelEmbeddingAuthorityScope
                or type(self.child_grant) is not ScopedPermissionGrant
                or type(self.source_vector_space) is not _MemoryRevectorizationVectorSpaceIdentity
                or type(self.target_vector_space) is not _MemoryRevectorizationTargetVectorSpace
                or type(self.desired_embedding_settings_revision) is not str
                or not self.desired_embedding_settings_revision
                or type(self._prepared_database) is not _PreparedMemoryProviderDatabase
                or self._prepared_database.binding.operation_binding_digest != self.binding.digest
                or type(self._handler_certificate) is not _MemoryRevectorizationHandlerCertificate
                or self._handler_certificate._prepared_database is not self._prepared_database
                or type(self._pin_claim) is not _MemoryRevectorizationProviderContextPinClaim
                or (self.phase is _MemoryRevectorizationProviderContextPhase.BUILD)
                is not (type(self.document_embedding_child) is _PresealedModelEmbeddingChild)
            ):
                raise ValueError
        except Exception:
            if type(self._pin_claim) is _MemoryRevectorizationProviderContextPinClaim:
                self._pin_claim._revoke()
            raise _unavailable() from None

    @property
    def handler_certificate(self) -> _MemoryRevectorizationHandlerCertificate:
        return self._handler_certificate

    @property
    def prepared_database(self) -> _PreparedMemoryProviderDatabase:
        return self._prepared_database

    def _claim_active_generation_pin(self) -> _VolatileMemoryActiveGenerationPin:
        return self._pin_claim._claim()

    def _revoke(self) -> None:
        self._pin_claim._revoke()

    def __repr__(self) -> str:
        return "<Memory revectorization reacquired provider attempt>"


def _reacquire_memory_revectorization_provider_attempt(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    acquisition: _MemoryRevectorizationJobAcquisition,
) -> _MemoryRevectorizationReacquiredProviderAttempt:
    """Rebuild one acquired context from current evidence without resolving source."""

    pin_evidence: _MemoryRevectorizationProviderContextPinEvidence | None = None
    try:
        exact_home, source_roots = _require_exact_host_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        if type(acquisition) is not _MemoryRevectorizationJobAcquisition:
            raise ValueError
        acquisition.__post_init__()
        authorization_record = acquisition.authorization_record
        current_memory = _resolve_current_memory_provider_database_evidence(
            app_home=exact_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=authorization_record.provider_id,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        )
        _require_current_memory_matches_acquisition(
            evidence=current_memory,
            acquisition=acquisition,
        )

        memory_scope = MemoryScopeProfile(authorization_record.memory_scope_id)
        memory_scope_digest = scoped_authority_scope_digest(
            {
                "schema_id": MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                "schema_version": MEMORY_OPERATION_PROFILE_SCHEMA_VERSION,
                "memory_scope_id": memory_scope.memory_scope_id,
            }
        )
        if memory_scope_digest != authorization_record.memory_scope_digest:
            raise ValueError
        read_purpose = MemoryRevectorizationProviderContextPinReadPurpose(
            job_id=authorization_record.job_id,
            job_authorization_digest=authorization_record.authorization_digest,
            acquisition_generation=acquisition.acquisition_generation,
        )
        pin_evidence = _read_memory_revectorization_provider_context_pin_evidence(
            home=exact_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=authorization_record.provider_id,
            memory_scope=memory_scope,
            read_purpose=read_purpose,
        )
        _require_pin_provider_matches_current(
            pin=pin_evidence,
            current=current_memory,
            acquisition=acquisition,
        )

        desired_revision = acquisition.metadata.payload["desired_settings_revision"]
        desired_target = _resolve_desired_target(
            app_home=exact_home,
            source_roots=source_roots,
            provider=pin_evidence.provider,
            expected_revision=desired_revision,
        )
        sealed_target = acquisition.metadata.payload["target_embedding"]
        _require_desired_selector_matches_sealed_target(
            selector=desired_target.selector,
            sealed_target=sealed_target,
        )
        eligibility = _inspect_memory_revectorization_target_eligibility(
            home=exact_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            provider_id=desired_target.selector.provider_id,
            model_id=desired_target.selector.model_id,
        )
        _require_eligibility_matches_sealed_target(
            eligibility=eligibility,
            sealed_target=sealed_target,
        )
        target_binding = resolve_model_embedding_operation_binding(
            home=exact_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            caller_plugin_id=pin_evidence.provider.provider_plugin_id,
            provider_id=eligibility.provider_id,
            model_id=eligibility.model_id,
        )
        _require_target_binding_matches_eligibility(
            target_binding=target_binding,
            eligibility=eligibility,
            provider=pin_evidence.provider,
        )
        target_scope = _target_scope_from_binding(target_binding)
        _require_current_target_matches_seal(
            target_binding=target_binding,
            target_scope=target_scope,
            sealed_target=sealed_target,
        )
        child_grant = _child_grant(
            caller_plugin_id=pin_evidence.provider.provider_plugin_id,
            target_scope=target_scope,
        )
        _require_active_child_grant(
            app_home=exact_home,
            grant=child_grant,
            target_scope=target_scope,
        )

        source = acquisition.metadata.payload["source"]
        binding = MemoryRevectorizeBinding.from_parts(
            provider_id=pin_evidence.provider.provider_id,
            provider_plugin_id=pin_evidence.provider.provider_plugin_id,
            provider_activated_manifest_digest=(
                pin_evidence.provider.provider_activated_manifest_digest
            ),
            provider_runtime_artifact_revision=(
                pin_evidence.provider.provider_runtime_artifact_revision
            ),
            memory_scope_id=authorization_record.memory_scope_id,
            memory_scope_digest=pin_evidence.provider.memory_scope_digest,
            source_embedding_provider_id=source["embedding_provider_id"],
            source_embedding_model_id=source["embedding_model_id"],
            source_vector_space_digest=source["vector_space_digest"],
            target_embedding_binding_payload=target_binding.payload,
            target_embedding_authority_scope=target_scope,
            target_connection_type_digest=eligibility.connection_type_digest,
            desired_settings_revision=desired_revision,
        )
        authority_scope = MemoryRevectorizeAuthorityScope.from_binding(binding)
        _require_reconstructed_authority_matches_acquisition(
            acquisition=acquisition,
            binding=binding,
            authority_scope=authority_scope,
        )

        phase, active_role = _phase_and_role_for_acquired_pin(
            acquisition=acquisition,
            pin=pin_evidence,
            target_binding=target_binding,
        )
        source_vector_space = _MemoryRevectorizationVectorSpaceIdentity(
            provider_id=source["embedding_provider_id"],
            model_id=source["embedding_model_id"],
            schema_id=source["vector_space_schema_id"],
            digest=source["vector_space_digest"],
        )
        target_vector_space = _MemoryRevectorizationTargetVectorSpace.from_vector_space(
            provider_id=target_binding.provider_id,
            vector_space=target_binding.vector_space,
        )
        document_child = (
            _PresealedModelEmbeddingChild(
                binding=target_binding,
                authority_scope=target_scope,
                purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
            )
            if phase is _MemoryRevectorizationProviderContextPhase.BUILD
            else None
        )
        prepared_database = _prepare_memory_provider_database(
            home=exact_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=binding.provider_id,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            operation_binding_digest=binding.digest,
        )
        handler = _exact_memory_revectorization_handler(
            mounted_runtime.loading_result,
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
        )
        handler_certificate = _MemoryRevectorizationHandlerCertificate(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
            _prepared_database=prepared_database,
            _handler=handler,
        )
        pin_claim = _MemoryRevectorizationProviderContextPinClaim(pin_evidence._active_pin)
        attempt = _MemoryRevectorizationReacquiredProviderAttempt(
            acquisition=acquisition,
            phase=phase,
            active_generation_role=active_role,
            binding=binding,
            authority_scope=authority_scope,
            target_embedding_binding=target_binding,
            target_embedding_authority_scope=target_scope,
            child_grant=child_grant,
            source_vector_space=source_vector_space,
            target_vector_space=target_vector_space,
            desired_embedding_settings_revision=desired_revision,
            document_embedding_child=document_child,
            _prepared_database=prepared_database,
            _handler_certificate=handler_certificate,
            _pin_claim=pin_claim,
        )
        pin_evidence = None
        return attempt
    except _MemoryRevectorizationReacquisitionUnavailable:
        raise
    except Exception:
        raise _unavailable() from None
    finally:
        if pin_evidence is not None:
            with suppress(BaseException):
                pin_evidence._revoke()


def _require_exact_host_inputs(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path) or isinstance(
        plugin_source_roots,
        str | bytes | Path,
    ):
        raise ValueError
    exact_home = resolve_home(app_home)
    source_roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
    if (
        not source_roots
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(mounted_runtime.loading_result) is not PluginRuntimeLoadingResult
        or not mounted_runtime._matches_host_identity(
            app_home=exact_home,
            source_roots=source_roots,
        )
    ):
        raise ValueError
    return exact_home, source_roots


def _require_current_memory_matches_acquisition(
    *,
    evidence: _CurrentMemoryProviderDatabaseEvidence,
    acquisition: _MemoryRevectorizationJobAcquisition,
) -> None:
    provider = acquisition.metadata.payload["provider"]
    if (
        type(evidence) is not _CurrentMemoryProviderDatabaseEvidence
        or evidence.provider_id != provider["provider_id"]
        or evidence.provider_plugin_id != provider["provider_plugin_id"]
        or evidence.capability_name != provider["capability_name"]
        or evidence.activated_manifest_digest != provider["activated_manifest_digest"]
        or evidence.runtime_artifact_revision != provider["runtime_artifact_revision"]
    ):
        raise ValueError


def _require_pin_provider_matches_current(
    *,
    pin: _MemoryRevectorizationProviderContextPinEvidence,
    current: _CurrentMemoryProviderDatabaseEvidence,
    acquisition: _MemoryRevectorizationJobAcquisition,
) -> None:
    provider = pin.provider
    purpose = provider.read_purpose
    authorization_record = acquisition.authorization_record
    if (
        type(pin) is not _MemoryRevectorizationProviderContextPinEvidence
        or (
            provider.provider_id,
            provider.provider_plugin_id,
            provider.capability_name,
            provider.contract_steward_plugin_id,
            provider.contract_id,
            provider.contract_digest,
            provider.plugin_version,
            provider.provider_activated_manifest_digest,
            provider.provider_runtime_artifact_revision,
            provider.activation_event_id,
            provider.migrations,
        )
        != (
            current.provider_id,
            current.provider_plugin_id,
            current.capability_name,
            current.contract_steward_plugin_id,
            current.contract_id,
            current.contract_digest,
            current.plugin_version,
            current.activated_manifest_digest,
            current.runtime_artifact_revision,
            current.activation_event_id,
            current.migrations,
        )
        or provider.memory_scope_digest != authorization_record.memory_scope_digest
        or purpose.job_id != authorization_record.job_id
        or purpose.job_authorization_digest != authorization_record.authorization_digest
        or purpose.acquisition_generation != acquisition.acquisition_generation
    ):
        raise ValueError


def _require_desired_selector_matches_sealed_target(
    *,
    selector: Any,
    sealed_target: Mapping[str, Any],
) -> None:
    if (
        selector.capability_name != "model.embed"
        or selector.provider_id != sealed_target["provider"]["provider_id"]
        or selector.model_id != sealed_target["model"]["model_id"]
    ):
        raise ValueError


def _require_eligibility_matches_sealed_target(
    *,
    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget,
    sealed_target: Mapping[str, Any],
) -> None:
    if type(eligibility) is not _EligibleMemoryRevectorizationEmbeddingTarget:
        raise ValueError
    provider = sealed_target["provider"]
    if (
        eligibility.provider_id != provider["provider_id"]
        or eligibility.provider_plugin_id != provider["provider_plugin_id"]
        or eligibility.model_id != sealed_target["model"]["model_id"]
        or eligibility.provider_class != provider["provider_class"]
        or eligibility.data_egress_class != sealed_target["data_egress"]["class"]
        or eligibility.connection_type_id != sealed_target["connection"]["connection_type_id"]
        or eligibility.connection_type_digest
        != sealed_target["connection"]["connection_type_digest"]
    ):
        raise ValueError


def _require_current_target_matches_seal(
    *,
    target_binding: ModelEmbeddingOperationBindingContext,
    target_scope: ModelEmbeddingAuthorityScope,
    sealed_target: Mapping[str, Any],
) -> None:
    if (
        target_binding.schema_id != sealed_target["binding"]["schema_id"]
        or target_binding.digest != sealed_target["binding"]["digest"]
        or target_binding.provider_activated_manifest_digest
        != sealed_target["provider"]["activated_manifest_digest"]
        or target_binding.provider_runtime_artifact_revision
        != sealed_target["provider"]["runtime_artifact_revision"]
        or target_binding.vector_space_digest != sealed_target["vector_space"]["digest"]
        or target_binding.vector_space.payload["schema_id"]
        != sealed_target["vector_space"]["schema_id"]
        or target_scope.schema_id != sealed_target["authority_scope"]["schema_id"]
        or target_scope.digest != sealed_target["authority_scope"]["digest"]
    ):
        raise ValueError


def _require_reconstructed_authority_matches_acquisition(
    *,
    acquisition: _MemoryRevectorizationJobAcquisition,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> None:
    if (
        binding.digest != acquisition.binding.digest
        or authority_scope.digest != acquisition.authority_scope.digest
    ):
        raise ValueError
    revalidate_memory_revectorize_authority_scope(authority_scope, binding=binding)
    revalidate_memory_revectorize_job_metadata(
        acquisition.metadata,
        binding=binding,
        authority_scope=authority_scope,
    )
    revalidate_memory_revectorize_job_authorization(
        acquisition.authorization_record.authorization,
        job_metadata=acquisition.metadata,
        binding=binding,
        authority_scope=authority_scope,
    )


def _phase_and_role_for_acquired_pin(
    *,
    acquisition: _MemoryRevectorizationJobAcquisition,
    pin: _MemoryRevectorizationProviderContextPinEvidence,
    target_binding: ModelEmbeddingOperationBindingContext,
) -> tuple[
    _MemoryRevectorizationProviderContextPhase,
    _MemoryRevectorizationActiveGenerationRole,
]:
    source = acquisition.metadata.payload["source"]
    source_fingerprint = (
        source["embedding_provider_id"],
        source["embedding_model_id"],
        source["vector_space_digest"],
    )
    target_fingerprint = (
        target_binding.provider_id,
        target_binding.model_id,
        target_binding.vector_space_digest,
    )
    active_fingerprint = (
        pin.embedding_provider_id,
        pin.embedding_model_id,
        pin.vector_space_digest,
    )
    if source_fingerprint == target_fingerprint:
        raise ValueError
    source_active = active_fingerprint == source_fingerprint
    target_active = active_fingerprint == target_fingerprint
    lane = acquisition.lane
    mapping = {
        (
            _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
            True,
            False,
        ): (
            _MemoryRevectorizationProviderContextPhase.BUILD,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        ),
        (
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
            True,
            False,
        ): (
            _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        ),
        (
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
            True,
            False,
        ): (
            _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE,
        ),
        (
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
            False,
            True,
        ): (
            _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION,
            _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE,
        ),
    }
    try:
        return mapping[(lane, source_active, target_active)]
    except KeyError:
        raise ValueError from None


def _exact_memory_revectorization_handler(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
    provider_plugin_id: str,
) -> ProviderHandlerReference:
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or type(runtime.provider_handlers) is not tuple
    ):
        raise ValueError
    matches: list[ProviderHandlerReference] = []
    for reference in runtime.provider_handlers:
        if type(reference) is not ProviderHandlerReference:
            raise ValueError
        exact = rematerialize_provider_handler_reference(reference)
        if exact != reference:
            raise ValueError
        if (
            exact.provider_id,
            exact.provider_plugin_id,
            exact.capability_name,
        ) == (
            provider_id,
            provider_plugin_id,
            MEMORY_REVECTORIZE_CAPABILITY_NAME,
        ):
            matches.append(exact)
    if len(matches) != 1 or not matches[0].accepts_context:
        raise ValueError
    return matches[0]


def _require_synchronous_handler_thread() -> None:
    """Keep async-result cleanup on the exact thread that owns the context."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise ValueError


def _is_escaped_handler_result(value: object) -> bool:
    return inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)


def _close_escaped_handler_result(value: object) -> None:
    """Finish or poison a forbidden continuation before its runtime scope ends."""

    if inspect.isasyncgen(value):
        _run_async_cleanup(value.aclose())
        return
    if inspect.isgenerator(value) or inspect.iscoroutine(value):
        value.close()
        return
    if asyncio.isfuture(value):
        _cancel_future_to_completion(value)
        return
    if inspect.isawaitable(value):
        _cancel_or_close_custom_awaitable(value)


def _run_async_cleanup(awaitable: object) -> None:
    async def finish() -> None:
        await awaitable  # type: ignore[misc]

    asyncio.run(finish())


def _cancel_future_to_completion(value: object) -> None:
    if not asyncio.isfuture(value):
        raise ValueError
    future = value
    loop = future.get_loop()
    if future.done():
        _consume_future_outcome(future)
        return
    if loop.is_closed():
        with suppress(Exception):
            future.cancel()
        _force_close_task_coroutine(future)
        if future.done():
            _consume_future_outcome(future)
        return
    if loop.is_running():
        completed = Event()

        def cancel() -> None:
            future.cancel()
            future.add_done_callback(lambda _future: completed.set())

        loop.call_soon_threadsafe(cancel)
        completed.wait()
        _consume_future_outcome(future)
        return
    future.cancel()

    async def settle() -> None:
        with suppress(BaseException):
            await future

    loop.run_until_complete(settle())
    _consume_future_outcome(future)


def _complete_future_cleanup(value: object) -> None:
    if not asyncio.isfuture(value):
        raise ValueError
    future = value
    loop = future.get_loop()
    if future.done():
        _consume_future_outcome(future)
        return
    if loop.is_closed():
        _force_close_task_coroutine(future)
        raise ValueError
    if loop.is_running():
        completed = Event()
        loop.call_soon_threadsafe(
            future.add_done_callback,
            lambda _future: completed.set(),
        )
        completed.wait()
        _consume_future_outcome(future)
        return

    async def settle() -> None:
        with suppress(BaseException):
            await future

    loop.run_until_complete(settle())
    _consume_future_outcome(future)


def _consume_future_outcome(future: object) -> None:
    if not asyncio.isfuture(future) or not future.done():
        raise ValueError
    try:
        result = future.result()
    except BaseException:
        return
    if _is_escaped_handler_result(result):
        _close_escaped_handler_result(result)


def _force_close_task_coroutine(future: object) -> None:
    if not isinstance(future, asyncio.Task):
        return
    coroutine = future.get_coro()
    close = getattr(coroutine, "close", None)
    if callable(close):
        with suppress(Exception):
            close()
    with suppress(Exception):
        future._log_destroy_pending = False  # type: ignore[attr-defined]


def _cancel_or_close_custom_awaitable(value: object) -> None:
    first_failure: BaseException | None = None
    close_was_callable = False
    for method_name in ("cancel", "close"):
        try:
            cleanup = getattr(value, method_name, None)
            if not callable(cleanup):
                continue
            if method_name == "close":
                close_was_callable = True
            _complete_custom_cleanup_result(owner=value, result=cleanup())
        except BaseException as exc:
            if first_failure is None:
                first_failure = exc
    if not close_was_callable:
        try:
            iterator = value.__await__()  # type: ignore[attr-defined]
            iterator_close = getattr(iterator, "close", None)
            if not callable(iterator_close):
                raise ValueError
            _complete_custom_cleanup_result(owner=value, result=iterator_close())
        except BaseException as exc:
            if first_failure is None:
                first_failure = exc
    if first_failure is not None:
        raise first_failure


def _complete_custom_cleanup_result(*, owner: object, result: object) -> None:
    if result is None or isinstance(result, bool | int | str | bytes):
        return
    if result is owner:
        raise ValueError
    if inspect.isasyncgen(result):
        _run_async_cleanup(result.aclose())
        return
    if inspect.isgenerator(result):
        result.close()
        return
    if asyncio.isfuture(result):
        _complete_future_cleanup(result)
        return
    if inspect.isawaitable(result):
        _run_async_cleanup(result)


def _unavailable() -> _MemoryRevectorizationReacquisitionUnavailable:
    return _MemoryRevectorizationReacquisitionUnavailable(_REACQUISITION_UNAVAILABLE_REASON)
