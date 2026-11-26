from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from inspect import getattr_static
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _active_generation_vector_space_mismatch,
    _MemoryActiveGenerationPinQuery,
    _MemoryActiveGenerationPinResolverContext,
    _MemoryActiveGenerationPinState,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _ResolvedMemoryActiveGenerationPin,
    _validate_operation_nonce,
    _validate_pin_result,
    _validate_prebinding_selection,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory.operation_contracts.bindings import _profile_digest
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
    MEMORY_LIMITS_PROFILE_SCHEMA_ID,
    MEMORY_POLICY_PROFILE_SCHEMA_ID,
    MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileAdmissionFence,
    _MemoryProfileLaneAdmission,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _memory_provider_runtime_evidence_from_currentness,
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
    _revalidate_memory_retention_inference_currentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _compose_memory_runtime_evidence,
    _MemoryRuntimeEvidence,
    _resolve_memory_prebinding_runtime_evidence,
    _revalidate_memory_prebinding_runtime_evidence,
    _source_evidence,
    _source_roots,
)
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_active_generation_pin_database,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingBindingError,
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
    _resolve_compatible_model_embedding_operation_binding,
    _resolve_compatible_profile_scoped_model_embedding_operation_binding,
    _resolve_profile_scoped_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery


def _current_memory_profile_runtime_evidence(
    fence: _MemoryProfileAdmissionFence,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    *,
    _source_discovery: SourcePluginDiscovery | None = None,
    runtime_observation=None,
    host_observations=None,
) -> _MemoryRuntimeEvidence:
    if runtime_observation is None:
        published = provider_currentness._published
        publications = (
            *fence.admission_lease._runtime_publications(),
            None if published is None else published[0],
        )
        boundary = (
            observe_runtime_publications(publications)
            if host_observations is None
            else host_observations.host_runtime(publications)
        )
    else:
        boundary = nullcontext(runtime_observation)
    with boundary as observation:
        fence.revalidate(runtime_observation=observation)
        current = _memory_profile_runtime_evidence(
            fence, provider_currentness, _source_discovery, observation
        )
        fence.revalidate(runtime_observation=observation)
        return current


def _memory_profile_runtime_evidence(fence, provider_currentness, discovery, observation):
    """Read the provider while the caller owns the enclosing admission checks."""
    provider_evidence = _memory_provider_runtime_evidence_from_currentness(
        runtime_snapshot=fence.runtime,
        currentness=provider_currentness,
        _source_discovery=discovery,
        runtime_observation=observation,
    )
    return _compose_memory_runtime_evidence(
        caller_activation=fence.caller_activation,
        provider_evidence=provider_evidence,
    )


def _require_memory_profile_resolver_current(
    *,
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    admission: _MemoryProfileLaneAdmission,
) -> None:
    if not admission.resolver_inspected:
        return
    current_resolver = _exact_memory_profile_pin_resolver_or_none(runtime, evidence)
    selected_resolver = admission.selected_resolver
    selected_resolver_callable = admission.selected_resolver_callable
    if selected_resolver is None:
        if current_resolver is not None or selected_resolver_callable is not None:
            raise _pin_unavailable()
        return
    _require_memory_profile_selected_resolver_current(
        runtime=runtime,
        evidence=evidence,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
    )


def _require_memory_profile_selected_resolver_current(
    *,
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any] | None,
) -> None:
    current_resolver = _exact_memory_profile_pin_resolver(runtime, evidence)
    if (
        current_resolver is not selected_resolver
        or object.__getattribute__(current_resolver, "resolver") is not selected_resolver_callable
    ):
        raise _pin_unavailable()


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryProfileCallbackCurrentness:
    """Closed Memory host validation that joins an embedding metadata read."""

    fence: _MemoryProfileAdmissionFence
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection
    provider_currentness: _MemoryProviderRuntimeCurrentness
    retention_currentness: _MemoryRetentionInferenceCurrentness | None
    evidence: _MemoryRuntimeEvidence
    selected_resolver: MemoryActiveGenerationPinResolverReference
    selected_resolver_callable: Callable[[Any, Any], Any]

    @property
    def runtime(self):
        return self.fence.runtime

    def publications(self):
        published = self.provider_currentness._published
        return (
            *self.fence.admission_lease._runtime_publications(),
            None if published is None else published[0],
        )

    def require_observed(self, observation):
        _validate_memory_profile_callback_host(
            fence=self.fence,
            selection=self.selection,
            provider_currentness=self.provider_currentness,
            retention_currentness=self.retention_currentness,
            evidence=self.evidence,
            selected_resolver=self.selected_resolver,
            selected_resolver_callable=self.selected_resolver_callable,
            runtime_observation=observation,
        )

    def require_in_session(self, session):
        _revalidate_memory_profile_callback_host(
            fence=self.fence,
            selection=self.selection,
            provider_currentness=self.provider_currentness,
            retention_currentness=self.retention_currentness,
            evidence=self.evidence,
            selected_resolver=self.selected_resolver,
            selected_resolver_callable=self.selected_resolver_callable,
            storage_session=session,
        )

    def __call__(self):
        self.require_in_session(None)


def _revalidate_memory_profile_callback_host(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
    storage_session=None,
    host_observations=None,
) -> None:
    """Revalidate the complete callback-free host route at a plugin boundary."""

    published = provider_currentness._published
    publications = (
        *fence.admission_lease._runtime_publications(),
        None if published is None else published[0],
    )
    if host_observations is not None and storage_session is not None:
        raise _pin_unavailable()
    boundary = (
        observe_runtime_publications(publications, storage_session=storage_session)
        if host_observations is None
        else host_observations.host_runtime(publications)
    )
    with boundary as observation:
        _validate_memory_profile_callback_host(
            fence=fence,
            selection=selection,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
            runtime_observation=observation,
        )


def _validate_memory_profile_callback_host(
    *,
    fence,
    selection,
    provider_currentness,
    retention_currentness,
    evidence,
    selected_resolver,
    selected_resolver_callable,
    runtime_observation,
) -> None:
    """Pure host validation; the observation cannot escape this boundary."""

    fence.revalidate(runtime_observation=runtime_observation)
    publication = fence.runtime._publication_metadata
    discovery = (
        discover_source_plugins(fence.plugin_source_roots)
        if publication is None
        else publication.host_source_inputs()[0]
    )
    current = _memory_profile_runtime_evidence(
        fence, provider_currentness, discovery, runtime_observation
    )
    if current != evidence:
        raise _pin_unavailable()
    _require_memory_profile_selected_resolver_current(
        runtime=fence.runtime,
        evidence=current,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
    )
    if type(selection) is _MemoryRecallPrebindingSelection:
        if retention_currentness is not None:
            raise _pin_unavailable()
    elif type(selection) is _MemoryObservePrebindingSelection:
        dependency = selection.retention_inference
        if dependency is None:
            if retention_currentness is not None:
                raise _pin_unavailable()
        else:
            _revalidate_memory_retention_inference_currentness(
                runtime_snapshot=fence.runtime,
                provider_currentness=provider_currentness,
                owner_activation=current.provider_activation,
                dependency=dependency,
                currentness=retention_currentness,
                _source_discovery=discovery,
                runtime_observation=runtime_observation,
            )
    else:
        raise _pin_unavailable()
    fence.revalidate(runtime_observation=runtime_observation)


def _resolve_prebinding_runtime_evidence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    capability_name: str,
    contract_identity: tuple[str, str, str],
) -> tuple[tuple[Path, ...], PluginRuntimeLoadingResult, _MemoryRuntimeEvidence]:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _pin_unavailable()
    roots = _source_roots(plugin_source_roots)
    runtime = mounted_runtime.loading_result
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise _pin_unavailable()
    source = _source_evidence(home=home, source_roots=roots)
    evidence = _resolve_memory_prebinding_runtime_evidence(
        runtime_snapshot=runtime,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        source=source,
        caller_activation=None,
    )
    return roots, runtime, evidence


def _resolve_active_generation_pin(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    operation_nonce: str,
    capability_name: str,
    contract_identity: tuple[str, str, str],
) -> tuple[
    tuple[Path, ...],
    PluginRuntimeLoadingResult,
    _MemoryRuntimeEvidence,
    _ResolvedMemoryActiveGenerationPin,
]:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _pin_unavailable()
    roots = _source_roots(plugin_source_roots)
    runtime = mounted_runtime.loading_result
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise _pin_unavailable()
    source = _source_evidence(home=home, source_roots=roots)
    evidence = _resolve_memory_prebinding_runtime_evidence(
        runtime_snapshot=runtime,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        source=source,
        caller_activation=None,
    )
    resolver = _exact_pin_resolver(runtime, evidence)
    query = _MemoryActiveGenerationPinQuery(
        memory_scope_id=selection.memory_scope.memory_scope_id,
        operation_nonce=operation_nonce,
    )

    def resolve_with_database(provider_database: Any) -> Any:
        context = _MemoryActiveGenerationPinResolverContext(provider_database)
        try:
            return resolver.resolve(query, context)
        finally:
            context._revoke()

    (
        memory_scope_digest,
        recipient_digest,
        downstream_flow_digest,
        policy_digest,
        limits_digest,
    ) = _preflight_profile_digests(selection)
    prepared_database = _prepare_memory_active_generation_pin_database(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        caller_activated_manifest_digest=evidence.caller_activation.manifest_digest,
        provider_id=evidence.provider.provider_id,
        capability_name=evidence.provider.capability_name,
        participant_ordinal=selection.participant_ordinal,
        participant_required=selection.participant_required,
        memory_scope_digest=memory_scope_digest,
        recipient_digest=recipient_digest,
        downstream_flow_digest=downstream_flow_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        operation_nonce=query.operation_nonce,
    )

    def revalidate() -> None:
        current = _revalidate_memory_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            evidence=evidence,
        )
        current_resolver = _exact_pin_resolver(runtime, current)
        if object.__getattribute__(current_resolver, "resolver") is not (
            object.__getattribute__(resolver, "resolver")
        ):
            raise _pin_unavailable()
        _require_preflight_inputs_current(
            selection=selection,
            query=query,
            evidence=current,
            binding=prepared_database.binding,
        )

    raw_result = _read_prepared_memory_active_generation_pin_database(
        prepared=prepared_database,
        memory_scope_id=query.memory_scope_id,
        revalidate=revalidate,
        work=resolve_with_database,
    )
    return roots, runtime, evidence, _validate_pin_result(raw_result)


def _require_preflight_inputs_current(
    *,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    query: _MemoryActiveGenerationPinQuery,
    evidence: _MemoryRuntimeEvidence,
    binding: MemoryActiveGenerationPinDatabaseBinding,
) -> None:
    _validate_prebinding_selection(selection)
    if type(binding) is not MemoryActiveGenerationPinDatabaseBinding:
        raise _pin_unavailable()
    profile_digests = _preflight_profile_digests(selection)
    if (
        binding.caller_plugin_id != evidence.caller_activation.plugin_id
        or binding.caller_activated_manifest_digest != evidence.caller_activation.manifest_digest
        or binding.provider_id != evidence.provider.provider_id
        or binding.provider_id != selection.provider_id
        or binding.provider_plugin_id != evidence.provider.provider_plugin_id
        or binding.capability_name != evidence.provider.capability_name
        or binding.provider_activated_manifest_digest
        != evidence.provider_activation.manifest_digest
        or binding.provider_runtime_artifact_revision
        != evidence.provider_activation.runtime_artifact_revision
        or binding.contract_steward_plugin_id != evidence.provider_contract.steward_plugin_id
        or binding.contract_id != evidence.provider_contract.contract_id
        or binding.contract_digest != evidence.provider_contract.contract_digest
        or binding.participant_ordinal != selection.participant_ordinal
        or binding.participant_required is not selection.participant_required
        or binding.operation_nonce != query.operation_nonce
        or (
            binding.memory_scope_digest,
            binding.recipient_digest,
            binding.downstream_flow_digest,
            binding.policy_digest,
            binding.limits_digest,
        )
        != profile_digests
    ):
        raise _pin_unavailable()


def _preflight_profile_digests(
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
) -> tuple[str, str, str, str, str]:
    return (
        _profile_digest(
            schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            identity_field="memory_scope_id",
            identity=selection.memory_scope.memory_scope_id,
        ),
        _profile_digest(
            schema_id=MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
            identity_field="recipient_id",
            identity=selection.recipient.recipient_id,
        ),
        _profile_digest(
            schema_id=MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
            identity_field="downstream_flow_id",
            identity=selection.downstream_flow.downstream_flow_id,
        ),
        _profile_digest(
            schema_id=MEMORY_POLICY_PROFILE_SCHEMA_ID,
            identity_field="policy_id",
            identity=selection.policy.policy_id,
        ),
        _profile_digest(
            schema_id=MEMORY_LIMITS_PROFILE_SCHEMA_ID,
            identity_field="limits_id",
            identity=selection.limits.limits_id,
        ),
    )


def _exact_pin_resolver(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> MemoryActiveGenerationPinResolverReference:
    resolver = _exact_pin_resolver_or_none(runtime, evidence)
    if resolver is None:
        raise _pin_unavailable()
    return resolver


def _exact_pin_resolver_or_none(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> MemoryActiveGenerationPinResolverReference | None:
    return _exact_pin_resolver_for_typed_evidence_or_none(runtime, evidence)


def _exact_memory_profile_pin_resolver(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> MemoryActiveGenerationPinResolverReference:
    resolver = _exact_memory_profile_pin_resolver_or_none(runtime, evidence)
    if resolver is None:
        raise _pin_unavailable()
    return resolver


def _exact_memory_profile_pin_resolver_or_none(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> MemoryActiveGenerationPinResolverReference | None:
    """Inspect only the exact selected route; unrelated resolver noise is irrelevant."""

    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or type(evidence) is not _MemoryRuntimeEvidence
    ):
        raise _pin_unavailable()
    selected_identity = (
        evidence.provider.provider_id,
        evidence.provider.provider_plugin_id,
        evidence.provider.capability_name,
    )
    references = runtime.memory_active_generation_pin_resolvers
    if type(references) is not tuple:
        raise _pin_unavailable()
    matches: list[MemoryActiveGenerationPinResolverReference] = []
    for reference in references:
        if type(reference) is not MemoryActiveGenerationPinResolverReference:
            if _static_memory_profile_resolver_identity(reference) == selected_identity:
                raise _pin_unavailable()
            continue
        provider_id = object.__getattribute__(reference, "provider_id")
        provider_plugin_id = object.__getattribute__(reference, "provider_plugin_id")
        capability_name = object.__getattribute__(reference, "capability_name")
        if any(
            type(value) is not str for value in (provider_id, provider_plugin_id, capability_name)
        ):
            continue
        raw_identity = (provider_id, provider_plugin_id, capability_name)
        if raw_identity != selected_identity:
            continue
        MemoryActiveGenerationPinResolverReference(
            provider_id=raw_identity[0],
            provider_plugin_id=raw_identity[1],
            capability_name=raw_identity[2],
            resolver=object.__getattribute__(reference, "resolver"),
        )
        matches.append(reference)
    if len(matches) > 1:
        raise _pin_unavailable()
    return matches[0] if matches else None


def _static_memory_profile_resolver_identity(value: object) -> tuple[str, str, str] | None:
    identity: list[str] = []
    for field_name in ("provider_id", "provider_plugin_id", "capability_name"):
        try:
            field_value = getattr_static(value, field_name)
        except Exception:
            return None
        if type(field_value) is not str:
            return None
        identity.append(field_value)
    return identity[0], identity[1], identity[2]


def _exact_pin_resolver_for_provider(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> MemoryActiveGenerationPinResolverReference:
    resolver = _exact_pin_resolver_for_typed_evidence_or_none(runtime, provider)
    if resolver is None:
        raise _pin_unavailable()
    return resolver


def _exact_pin_resolver_for_typed_evidence_or_none(
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence | MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> MemoryActiveGenerationPinResolverReference | None:
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise _pin_unavailable()
    if type(evidence) is _MemoryRuntimeEvidence:
        provider_id = evidence.provider.provider_id
        provider_plugin_id = evidence.provider.provider_plugin_id
        capability_name = evidence.provider.capability_name
    elif type(evidence) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
        provider_id = evidence.provider_id
        provider_plugin_id = evidence.provider_plugin_id
        capability_name = evidence.capability_name
    else:
        raise _pin_unavailable()
    references = runtime.memory_active_generation_pin_resolvers
    if type(references) is not tuple:
        raise _pin_unavailable()
    identities: set[tuple[str, str, str]] = set()
    matches: list[MemoryActiveGenerationPinResolverReference] = []
    for reference in references:
        if type(reference) is not MemoryActiveGenerationPinResolverReference:
            raise _pin_unavailable()
        exact = MemoryActiveGenerationPinResolverReference(
            provider_id=object.__getattribute__(reference, "provider_id"),
            provider_plugin_id=object.__getattribute__(reference, "provider_plugin_id"),
            capability_name=object.__getattribute__(reference, "capability_name"),
            resolver=object.__getattribute__(reference, "resolver"),
        )
        identity = (
            exact.provider_id,
            exact.provider_plugin_id,
            exact.capability_name,
        )
        if identity in identities:
            raise _pin_unavailable()
        identities.add(identity)
        if identity == (
            provider_id,
            provider_plugin_id,
            capability_name,
        ):
            matches.append(exact)
    if len(matches) > 1:
        raise _pin_unavailable()
    return matches[0] if matches else None


def _resolve_active_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    resolved: _ResolvedMemoryActiveGenerationPin,
) -> ModelEmbeddingOperationBindingContext:
    if (
        resolved.state is not _MemoryActiveGenerationPinState.ACTIVE
        or type(resolved.embedding_provider_id) is not str
        or type(resolved.embedding_model_id) is not str
        or type(resolved.vector_space_digest) is not str
    ):
        raise _pin_unavailable()
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=resolved.embedding_provider_id,
        model_id=resolved.embedding_model_id,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    if binding.vector_space_digest != resolved.vector_space_digest:
        try:
            binding = _resolve_compatible_model_embedding_operation_binding(
                home=home,
                runtime_snapshot=runtime_snapshot,
                binding=binding,
                expected_vector_space_digest=resolved.vector_space_digest,
            )
        except ModelEmbeddingBindingError:
            raise _active_generation_vector_space_mismatch() from None
    if binding.vector_space_digest != resolved.vector_space_digest:
        raise _active_generation_vector_space_mismatch()
    return binding


def _resolve_active_embedding_binding_profile(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    resolved: _ResolvedMemoryActiveGenerationPin,
    host_revalidate: Callable[[], None],
    mounted_runtime=None,
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    if (
        resolved.state is not _MemoryActiveGenerationPinState.ACTIVE
        or type(resolved.embedding_provider_id) is not str
        or type(resolved.embedding_model_id) is not str
        or type(resolved.vector_space_digest) is not str
    ):
        raise _pin_unavailable()
    binding, seal = _resolve_profile_scoped_model_embedding_operation_binding(
        mounted_runtime=mounted_runtime,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=resolved.embedding_provider_id,
        model_id=resolved.embedding_model_id,
        host_revalidate=host_revalidate,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    if binding.vector_space_digest != resolved.vector_space_digest:
        try:
            binding, seal = _resolve_compatible_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                binding=binding,
                seal=seal,
                expected_vector_space_digest=resolved.vector_space_digest,
            )
        except ModelEmbeddingBindingError:
            raise _active_generation_vector_space_mismatch() from None
    if binding.vector_space_digest != resolved.vector_space_digest:
        raise _active_generation_vector_space_mismatch()
    return binding, seal


def _resolve_desired_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> tuple[ModelEmbeddingOperationBindingContext, str]:
    provider_id, model_id, settings_revision = _resolve_desired_embedding_selection(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        evidence=evidence,
    )
    publication = runtime_snapshot._publication_metadata
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        storage_provider=None if publication is None else publication.storage_provider,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=provider_id,
        model_id=model_id,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    return binding, settings_revision


def _resolve_desired_embedding_binding_profile(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    host_revalidate: Callable[[], None],
    mounted_runtime=None,
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    str,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    provider_id, model_id, settings_revision = _resolve_desired_embedding_selection(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        evidence=evidence,
    )
    binding, seal = _resolve_profile_scoped_model_embedding_operation_binding(
        mounted_runtime=mounted_runtime,
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        host_revalidate=host_revalidate,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    return binding, settings_revision, seal


def _resolve_desired_embedding_selection(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> tuple[str, str, str]:
    publication = runtime_snapshot._publication_metadata
    if publication is not None:
        from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
            _memory_model_selection_in_storage,
        )

        with (
            publication.storage_provider.phase_session(
                readonly=True, expected_history=publication.history
            ) as owner,
            owner.admitted_read() as (session, _),
        ):
            selector, revision = _memory_model_selection_in_storage(
                home=home,
                source_roots=plugin_source_roots,
                memory_activation=evidence.provider_activation,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                runtime_snapshot=runtime_snapshot,
                session=session,
            )
        return selector.provider_id, selector.model_id, revision
    provider = None if publication is None else publication.storage_provider
    artifact = resolve_activated_plugin_settings_schema(
        home=home,
        plugin_source_roots=plugin_source_roots,
        plugin_id=evidence.provider_activation.plugin_id,
        storage_provider=provider,
    )
    if type(artifact) is not PluginSettingsSchemaArtifact:
        raise _pin_unavailable()
    inspection = get_plugin_settings(
        home=home,
        plugin_id=evidence.provider_activation.plugin_id,
        storage_provider=provider,
    )
    if (
        type(inspection) is not PluginSettingsInspectResult
        or type(inspection.snapshot) is not PluginSettingsSnapshotResult
    ):
        raise _pin_unavailable()
    snapshot = inspection.snapshot
    if (
        artifact.plugin_id != evidence.provider_activation.plugin_id
        or artifact.manifest_digest != evidence.provider_activation.manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
        or type(snapshot.revision) is not str
    ):
        raise _pin_unavailable()
    try:
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    except PluginSettingsValidationError:
        raise _pin_unavailable() from None
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if len(selectors) != 1:
        raise _pin_unavailable()
    selector = selectors[0]
    return selector.provider_id, selector.model_id, snapshot.revision


def _require_final_participant_matches_evidence(
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    evidence: _MemoryRuntimeEvidence,
) -> None:
    if (
        type(participant) not in (PreparedMemoryRecallParticipant, PreparedMemoryObserveParticipant)
        or participant.caller_activation != evidence.caller_activation
        or participant.provider != evidence.provider
        or participant.provider_activation != evidence.provider_activation
        or participant.provider_contract != evidence.provider_contract
        or participant.provider_load_result != evidence.provider_load_result
        or participant.handler.provider_id != evidence.handler.provider_id
        or participant.handler.provider_plugin_id != evidence.handler.provider_plugin_id
        or participant.handler.capability_name != evidence.handler.capability_name
        or participant.handler.accepts_context is not evidence.handler.accepts_context
        or participant.handler.handler is not evidence.handler.handler
    ):
        raise _pin_unavailable()


def _validate_admitted_plan(
    *,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    plan_type: type[PreparedMemoryRecallPlan] | type[PreparedMemoryObservePlan],
    lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
    lane_types: tuple[type[object], ...],
) -> None:
    if type(plan) is not plan_type or type(lanes) is not tuple:
        raise _pin_unavailable()
    try:
        plan.__post_init__()
    except Exception:
        raise _pin_unavailable() from None
    if len(plan.participants) != len(lanes):
        raise _pin_unavailable()
    operation_nonces: list[str] = []
    for participant, lane in zip(plan.participants, lanes, strict=True):
        if type(lane) not in lane_types or lane.participant is not participant:
            raise _pin_unavailable()
        lane.__post_init__()
        operation_nonces.append(_validate_operation_nonce(lane.operation_nonce))
    if len(operation_nonces) != len(set(operation_nonces)):
        raise _pin_unavailable()


def _new_operation_nonces(count: int) -> tuple[str, ...]:
    if type(count) is not int or count < 0:
        raise _pin_unavailable()
    nonces: list[str] = []
    attempts = 0
    maximum_attempts = count + 16
    while len(nonces) < count and attempts < maximum_attempts:
        attempts += 1
        candidate = _validate_operation_nonce(str(uuid4()))
        if candidate not in nonces:
            nonces.append(candidate)
    if len(nonces) != count:
        raise _pin_unavailable()
    return tuple(nonces)


def _validate_memory_profile_provider_database_snapshot(
    snapshot: MemoryProviderDatabaseOperationSnapshot | None,
) -> MemoryProviderDatabaseOperationSnapshot:
    if type(snapshot) is not MemoryProviderDatabaseOperationSnapshot:
        raise _pin_unavailable()
    try:
        snapshot.__post_init__()
    except Exception:
        raise _pin_unavailable() from None
    return snapshot


def _interrupt_profile_provider_database_operation_no_raise(
    operation: _MemoryProfileProviderDatabaseOperation | None,
) -> None:
    if operation is not None:
        with suppress(BaseException):
            operation.interrupt_and_revoke()


def _revoke_admitted_lanes_no_raise(lanes: tuple[object, ...]) -> None:
    if type(lanes) is not tuple:
        return
    for lane in lanes:
        with suppress(BaseException):
            active_pin = object.__getattribute__(lane, "_active_pin")
            if type(active_pin) is _VolatileMemoryActiveGenerationPin:
                active_pin._revoke()
        with suppress(BaseException):
            claim = object.__getattribute__(lane, "_claim")
            if type(claim) is _VolatileMemorySemanticInvocationClaim:
                claim._revoke()


def _revoke_memory_profile_admission_no_raise(
    admission_lease: _MemoryRecallProfilePlanAdmissionLease
    | _MemoryObserveProfilePlanAdmissionLease
    | None,
    lanes: tuple[object, ...],
) -> None:
    _revoke_admitted_lanes_no_raise(lanes)
    if type(admission_lease) not in (
        _MemoryRecallProfilePlanAdmissionLease,
        _MemoryObserveProfilePlanAdmissionLease,
    ):
        return
    with suppress(BaseException):
        admission_lease._revoke()


def _observe_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


def _recall_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    )


__all__: tuple[str, ...] = ()
