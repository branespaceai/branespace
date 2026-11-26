from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinQuery,
    _MemoryActiveGenerationPinResolverContext,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _ResolvedMemoryActiveGenerationPin,
    _revoke_resolved_pin_no_raise,
    _validate_operation_nonce,
    _validate_pin_result,
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryRetentionInferenceDependency,
    _profile_digest,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _NO_PERSISTENCE_POLICY_ID,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileAdmissionFence,
    _MemoryProfileLaneAdmission,
    _require_memory_profile_lane_matches_sealed_selection,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _current_memory_profile_runtime_evidence,
    _exact_memory_profile_pin_resolver_or_none,
    _exact_pin_resolver_for_provider,
    _observe_contract_identity,
    _recall_contract_identity,
    _require_memory_profile_resolver_current,
    _revoke_admitted_lanes_no_raise,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _certify_unpinned_memory_observe_profile_participant,
    _certify_unpinned_memory_recall_profile_participant,
    _materialize_memory_observe_profile_participant,
    _materialize_memory_recall_profile_participant,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _capture_memory_provider_runtime_currentness,
    _capture_memory_retention_inference_currentness,
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    _require_prepared_memory_profile_participant_current,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _MemoryRuntimeEvidence,
    _profile_memory_route_source_evidence,
    _resolve_memory_provider_prebinding_runtime_evidence,
    _source_roots,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_revectorization_active_generation_pin_database,
    _PreparedMemoryActiveGenerationPinDatabase,
    _revalidate_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.models.embedding.bindings import (
    _revalidate_profile_scoped_model_embedding_operation_binding,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationStartSourceEvidence:
    """Sealed, content-free result of the one START source-pin read."""

    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding
    state: _MemoryActiveGenerationPinState
    embedding_provider_id: str | None
    embedding_model_id: str | None
    vector_space_digest: str | None
    _prepared_database: _PreparedMemoryActiveGenerationPinDatabase = field(repr=False)
    _resolver_callable: Any = field(repr=False, compare=False)
    _mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            if (
                type(self.provider) is not MemoryRevectorizationActiveGenerationPinDatabaseBinding
                or type(self.state) is not _MemoryActiveGenerationPinState
                or type(self._prepared_database) is not _PreparedMemoryActiveGenerationPinDatabase
                or self._prepared_database.binding != self.provider
                or not callable(self._resolver_callable)
                or type(self._mounted_runtime) is not MountedPluginRuntime
            ):
                raise ValueError
            if self.state is _MemoryActiveGenerationPinState.EMPTY:
                if any(
                    value is not None
                    for value in (
                        self.embedding_provider_id,
                        self.embedding_model_id,
                        self.vector_space_digest,
                    )
                ):
                    raise ValueError
                return
            if (
                type(self.embedding_provider_id) is not str
                or not self.embedding_provider_id
                or type(self.embedding_model_id) is not str
                or not self.embedding_model_id
                or type(self.vector_space_digest) is not str
                or not self.vector_space_digest.startswith("sha256:")
                or len(self.vector_space_digest) != 71
                or any(
                    character not in "0123456789abcdef"
                    for character in self.vector_space_digest[7:]
                )
            ):
                raise ValueError
        except Exception:
            raise _pin_unavailable() from None

    def __repr__(self) -> str:
        return "<Memory revectorization START source evidence>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationProviderContextPinEvidence:
    """Sealed active result of one newly acquired provider-context pin read."""

    provider: MemoryRevectorizationActiveGenerationPinDatabaseBinding
    embedding_provider_id: str
    embedding_model_id: str
    vector_space_digest: str
    _active_pin: _VolatileMemoryActiveGenerationPin = field(
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        try:
            if (
                type(self.provider) is not MemoryRevectorizationActiveGenerationPinDatabaseBinding
                or type(self.provider.read_purpose)
                is not MemoryRevectorizationProviderContextPinReadPurpose
                or type(self.embedding_provider_id) is not str
                or not self.embedding_provider_id
                or type(self.embedding_model_id) is not str
                or not self.embedding_model_id
                or type(self.vector_space_digest) is not str
                or not self.vector_space_digest.startswith("sha256:")
                or len(self.vector_space_digest) != 71
                or any(
                    character not in "0123456789abcdef"
                    for character in self.vector_space_digest[7:]
                )
                or type(self._active_pin) is not _VolatileMemoryActiveGenerationPin
            ):
                raise ValueError
        except Exception:
            raise _pin_unavailable() from None

    def _revoke(self) -> None:
        self._active_pin._revoke()

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context pin evidence>"


def _read_memory_revectorization_start_source_evidence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    memory_scope: MemoryScopeProfile,
) -> _MemoryRevectorizationStartSourceEvidence:
    """Perform exactly one private pin read and return only sealed source evidence."""

    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        roots = _source_roots(plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise _pin_unavailable()
        runtime = mounted_runtime.loading_result
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise _pin_unavailable()
        if type(memory_scope) is not MemoryScopeProfile:
            raise _pin_unavailable()
        memory_scope.__post_init__()
        memory_scope_digest = _profile_digest(
            schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            identity_field="memory_scope_id",
            identity=memory_scope.memory_scope_id,
        )
        operation_nonce = str(uuid4())
        query = _MemoryActiveGenerationPinQuery(
            memory_scope_id=memory_scope.memory_scope_id,
            operation_nonce=operation_nonce,
        )
        prepared_database = _prepare_memory_revectorization_active_generation_pin_database(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            memory_scope_digest=memory_scope_digest,
            operation_nonce=query.operation_nonce,
            read_purpose=MemoryRevectorizationStartPinReadPurpose(),
        )
        provider = prepared_database.binding
        if type(provider) is not MemoryRevectorizationActiveGenerationPinDatabaseBinding:
            raise _pin_unavailable()
        resolver = _exact_pin_resolver_for_provider(
            runtime,
            provider=provider,
        )

        def resolve_with_database(provider_database: Any) -> Any:
            context = _MemoryActiveGenerationPinResolverContext(provider_database)
            try:
                return resolver.resolve(query, context)
            finally:
                context._revoke()

        def revalidate() -> None:
            current = _exact_pin_resolver_for_provider(
                mounted_runtime.loading_result,
                provider=provider,
            )
            if (
                object.__getattribute__(current, "resolver")
                is not object.__getattribute__(resolver, "resolver")
                or provider.operation_nonce != query.operation_nonce
                or provider.memory_scope_digest != memory_scope_digest
            ):
                raise _pin_unavailable()

        raw_result = _read_prepared_memory_active_generation_pin_database(
            prepared=prepared_database,
            memory_scope_id=query.memory_scope_id,
            work=resolve_with_database,
            revalidate=revalidate,
        )
        resolved = _validate_pin_result(raw_result)
        return _MemoryRevectorizationStartSourceEvidence(
            provider=provider,
            state=resolved.state,
            embedding_provider_id=resolved.embedding_provider_id,
            embedding_model_id=resolved.embedding_model_id,
            vector_space_digest=resolved.vector_space_digest,
            _prepared_database=prepared_database,
            _resolver_callable=object.__getattribute__(resolver, "resolver"),
            _mounted_runtime=mounted_runtime,
        )
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None
    finally:
        _revoke_resolved_pin_no_raise(resolved)


def _read_memory_revectorization_provider_context_pin_evidence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    memory_scope: MemoryScopeProfile,
    read_purpose: MemoryRevectorizationProviderContextPinReadPurpose,
) -> _MemoryRevectorizationProviderContextPinEvidence:
    """Perform the one Job-fenced read and retain its volatile active pin."""

    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        roots = _source_roots(plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise _pin_unavailable()
        runtime = mounted_runtime.loading_result
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise _pin_unavailable()
        if (
            type(memory_scope) is not MemoryScopeProfile
            or type(read_purpose) is not MemoryRevectorizationProviderContextPinReadPurpose
        ):
            raise _pin_unavailable()
        memory_scope.__post_init__()
        read_purpose.__post_init__()
        memory_scope_digest = _profile_digest(
            schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
            identity_field="memory_scope_id",
            identity=memory_scope.memory_scope_id,
        )
        operation_nonce = str(uuid4())
        query = _MemoryActiveGenerationPinQuery(
            memory_scope_id=memory_scope.memory_scope_id,
            operation_nonce=operation_nonce,
        )
        prepared_database = _prepare_memory_revectorization_active_generation_pin_database(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            memory_scope_digest=memory_scope_digest,
            operation_nonce=query.operation_nonce,
            read_purpose=read_purpose,
        )
        provider = prepared_database.binding
        if (
            type(provider) is not MemoryRevectorizationActiveGenerationPinDatabaseBinding
            or provider.read_purpose != read_purpose
            or provider.operation_nonce != query.operation_nonce
            or provider.memory_scope_digest != memory_scope_digest
        ):
            raise _pin_unavailable()
        resolver = _exact_pin_resolver_for_provider(
            runtime,
            provider=provider,
        )

        def resolve_with_database(provider_database: Any) -> Any:
            context = _MemoryActiveGenerationPinResolverContext(provider_database)
            try:
                return resolver.resolve(query, context)
            finally:
                context._revoke()

        def revalidate() -> None:
            current = _exact_pin_resolver_for_provider(
                mounted_runtime.loading_result,
                provider=provider,
            )
            if (
                object.__getattribute__(current, "resolver")
                is not object.__getattribute__(resolver, "resolver")
                or provider.read_purpose != read_purpose
                or provider.operation_nonce != query.operation_nonce
                or provider.memory_scope_digest != memory_scope_digest
            ):
                raise _pin_unavailable()

        raw_result = _read_prepared_memory_active_generation_pin_database(
            prepared=prepared_database,
            memory_scope_id=query.memory_scope_id,
            work=resolve_with_database,
            revalidate=revalidate,
        )
        resolved = _validate_pin_result(raw_result)
        if (
            resolved.state is not _MemoryActiveGenerationPinState.ACTIVE
            or type(resolved.embedding_provider_id) is not str
            or type(resolved.embedding_model_id) is not str
            or type(resolved.vector_space_digest) is not str
            or type(resolved._active_pin) is not _VolatileMemoryActiveGenerationPin
        ):
            raise _pin_unavailable()
        evidence = _MemoryRevectorizationProviderContextPinEvidence(
            provider=provider,
            embedding_provider_id=resolved.embedding_provider_id,
            embedding_model_id=resolved.embedding_model_id,
            vector_space_digest=resolved.vector_space_digest,
            _active_pin=resolved._active_pin,
        )
        resolved = None
        return evidence
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None
    finally:
        _revoke_resolved_pin_no_raise(resolved)


@contextmanager
def _memory_revectorization_start_runtime_fence(
    evidence: _MemoryRevectorizationStartSourceEvidence,
) -> Iterator[None]:
    """Recheck sealed runtime/provider/resolver evidence without another pin read."""

    scope = None
    try:
        if type(evidence) is not _MemoryRevectorizationStartSourceEvidence:
            raise _pin_unavailable()
        evidence.__post_init__()
        scope = evidence._mounted_runtime.open_operation_scope()
        scope.ensure_active()
        _revalidate_prepared_memory_active_generation_pin_database(evidence._prepared_database)
        current = _exact_pin_resolver_for_provider(
            evidence._mounted_runtime.loading_result,
            provider=evidence.provider,
        )
        if object.__getattribute__(current, "resolver") is not evidence._resolver_callable:
            raise _pin_unavailable()
        scope.ensure_active()
    except _MemoryActiveGenerationPinUnavailable:
        if scope is not None:
            scope.revoke()
        raise
    except Exception:
        if scope is not None:
            scope.revoke()
        raise _pin_unavailable() from None
    try:
        yield
    finally:
        scope.revoke()


def _admit_memory_recall_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _MemoryProfileLaneAdmission:
    lane: _AdmittedMemoryRecallLane | None = None
    try:
        if (
            type(fence) is not _MemoryProfileAdmissionFence
            or type(fence.admission_lease) is not _MemoryRecallProfilePlanAdmissionLease
            or type(selection) is not _MemoryRecallPrebindingSelection
        ):
            raise _pin_unavailable()
        _validate_operation_nonce(operation_nonce)
        provider_currentness, evidence, retention_currentness = (
            _resolve_memory_profile_lane_currentness(
                fence=fence,
                selection=selection,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=_recall_contract_identity(),
                retention_inference=None,
            )
        )
        resolver = _exact_memory_profile_pin_resolver_or_none(fence.runtime, evidence)
        resolver_callable = (
            None if resolver is None else object.__getattribute__(resolver, "resolver")
        )
        fence.revalidate_host()
        if resolver is not None:
            lane, embedding_currentness = _materialize_memory_recall_profile_participant(
                fence=fence,
                selection=selection,
                operation_nonce=operation_nonce,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                evidence=evidence,
                selected_resolver=resolver,
                selected_resolver_callable=resolver_callable,
            )
        else:
            lane = _certify_unpinned_memory_recall_profile_participant(
                fence=fence,
                selection=selection,
                operation_nonce=operation_nonce,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                evidence=evidence,
            )
            embedding_currentness = ()
        _current_memory_profile_runtime_evidence(
            fence, provider_currentness, host_observations=fence.host_observations
        )
        return _MemoryProfileLaneAdmission(
            lane=lane,
            selection=selection,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            embedding_currentness=embedding_currentness,
            resolver_inspected=True,
            selected_resolver=resolver,
            selected_resolver_callable=resolver_callable,
        )
    except _MemoryActiveGenerationPinUnavailable:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise
    except Exception:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise _pin_unavailable() from None
    except BaseException:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise


def _admit_memory_observe_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
) -> _MemoryProfileLaneAdmission:
    lane: _AdmittedMemoryObserveLane | None = None
    try:
        if (
            type(fence) is not _MemoryProfileAdmissionFence
            or type(fence.admission_lease) is not _MemoryObserveProfilePlanAdmissionLease
            or type(selection) is not _MemoryObservePrebindingSelection
        ):
            raise _pin_unavailable()
        _validate_operation_nonce(operation_nonce)
        provider_currentness, evidence, retention_currentness = (
            _resolve_memory_profile_lane_currentness(
                fence=fence,
                selection=selection,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=_observe_contract_identity(),
                retention_inference=selection.retention_inference,
            )
        )
        persistence_denied = selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
        resolver: MemoryActiveGenerationPinResolverReference | None = None
        if not persistence_denied:
            fence.revalidate_host()
            resolver = _exact_memory_profile_pin_resolver_or_none(fence.runtime, evidence)
            resolver_callable = (
                None if resolver is None else object.__getattribute__(resolver, "resolver")
            )
            fence.revalidate_host()
            if resolver is not None:
                lane, embedding_currentness = _materialize_memory_observe_profile_participant(
                    fence=fence,
                    selection=selection,
                    operation_nonce=operation_nonce,
                    provider_currentness=provider_currentness,
                    retention_currentness=retention_currentness,
                    evidence=evidence,
                    selected_resolver=resolver,
                    selected_resolver_callable=resolver_callable,
                )
            else:
                lane = _certify_unpinned_memory_observe_profile_participant(
                    fence=fence,
                    selection=selection,
                    operation_nonce=operation_nonce,
                    provider_currentness=provider_currentness,
                    retention_currentness=retention_currentness,
                    evidence=evidence,
                    require_resolver_absent=True,
                )
                embedding_currentness = ()
        else:
            resolver_callable = None
            lane = _certify_unpinned_memory_observe_profile_participant(
                fence=fence,
                selection=selection,
                operation_nonce=operation_nonce,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                evidence=evidence,
                require_resolver_absent=False,
            )
            embedding_currentness = ()
        _current_memory_profile_runtime_evidence(
            fence, provider_currentness, host_observations=fence.host_observations
        )
        return _MemoryProfileLaneAdmission(
            lane=lane,
            selection=selection,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            embedding_currentness=embedding_currentness,
            resolver_inspected=not persistence_denied,
            selected_resolver=resolver,
            selected_resolver_callable=resolver_callable,
        )
    except _MemoryActiveGenerationPinUnavailable:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise
    except Exception:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise _pin_unavailable() from None
    except BaseException:
        if lane is not None:
            _revoke_admitted_lanes_no_raise((lane,))
        raise


def _resolve_memory_profile_lane_currentness(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    retention_inference: MemoryRetentionInferenceDependency | None,
) -> tuple[
    _MemoryProviderRuntimeCurrentness,
    _MemoryRuntimeEvidence,
    _MemoryRetentionInferenceCurrentness | None,
]:
    fence.revalidate_host()
    source = _profile_memory_route_source_evidence(
        home=fence.app_home,
        source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        retention_inference=retention_inference,
    )
    provider_evidence = _resolve_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=fence.runtime,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=selection.provider_id,
        source=source,
    )
    provider_currentness = _capture_memory_provider_runtime_currentness(
        mounted_runtime=fence.mounted_runtime,
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        source=source,
        evidence=provider_evidence,
        host_observations=fence.host_observations,
    )
    evidence = _current_memory_profile_runtime_evidence(
        fence,
        provider_currentness,
        host_observations=fence.host_observations,
    )
    published = provider_currentness._published
    with (
        nullcontext(None)
        if fence.host_observations is None
        else fence.host_observations.host_runtime((None if published is None else published[0],))
    ) as observed:
        retention_currentness = (
            None
            if retention_inference is None
            else _capture_memory_retention_inference_currentness(
                runtime_snapshot=fence.runtime,
                provider_currentness=provider_currentness,
                owner_activation=evidence.provider_activation,
                dependency=retention_inference,
                runtime_observation=observed,
            )
        )
    fence.revalidate_host()
    return provider_currentness, evidence, retention_currentness


def _seal_memory_profile_admitted_lanes_without_callbacks(
    *,
    fence: _MemoryProfileAdmissionFence,
    admissions: tuple[_MemoryProfileLaneAdmission, ...],
) -> None:
    """Final callback-free all-lane currentness sweep."""

    if type(admissions) is not tuple:
        raise _pin_unavailable()
    publications = list(fence.admission_lease._runtime_publications())
    read_settings = False
    for admission in admissions:
        participant = _require_memory_profile_lane_matches_sealed_selection(admission)
        read_settings |= (
            participant.selection.dependency.desired_embedding_settings_revision is not None
        )
        published = admission.provider_currentness._published
        publications.append(None if published is None else published[0])
        publications.extend(seal._route._publication for seal in admission.embedding_currentness)
    # Runtime-only lanes share the explicit host cut. Desired settings retain
    # their admitted database read; neither grants a later provider callback.
    with fence.host_read(publications, read_settings=read_settings) as (session, observation):
        _validate_memory_profile_admitted_lanes(
            fence=fence,
            admissions=admissions,
            runtime_observation=observation,
            storage_session=session,
        )


def _validate_memory_profile_admitted_lanes(
    *, fence, admissions, runtime_observation, storage_session=None
):
    discovery = discover_source_plugins(fence.plugin_source_roots) if admissions else None
    for admission in admissions:
        participant = _require_memory_profile_lane_matches_sealed_selection(admission)
        embedding_seal = (
            admission.embedding_currentness[0] if admission.embedding_currentness else None
        )
        _require_prepared_memory_profile_participant_current(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=admission.provider_currentness,
            retention_currentness=admission.retention_currentness,
            participant=participant,
            sealed_embedding_binding=(None if embedding_seal is None else embedding_seal.binding),
            _source_discovery=discovery,
            runtime_observation=runtime_observation,
            storage_session=storage_session,
        )
        if embedding_seal is not None:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                seal=embedding_seal,
                runtime_observation=runtime_observation,
            )
        current = _current_memory_profile_runtime_evidence(
            fence,
            admission.provider_currentness,
            _source_discovery=discovery,
            runtime_observation=runtime_observation,
        )
        _require_memory_profile_resolver_current(
            runtime=fence.runtime,
            evidence=current,
            admission=admission,
        )
        fence.revalidate(runtime_observation=runtime_observation)


def _inspect_profile_lane_authority(
    self, *, custody, ordinal, storage_session=None, transaction_scope=None
):
    """One closed acquisition owns this lane's runtime and exact grant facts."""
    from branespace.app.services.memory.operation_coordination.plans.participant_read import (
        _MemoryParticipantRead,
    )

    from .admission import _require_memory_profile_lane_admission_custody_current

    self._validate_static_custody()
    owned = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
    if type(ordinal) is not int or not 0 <= ordinal < len(owned) or owned[ordinal] is not custody:
        raise _pin_unavailable()
    plan = self._profile_plan_metadata_snapshot()
    participant = _require_memory_profile_lane_admission_custody_current(
        admission=custody.admission,
        custody=custody,
        plan_snapshot=plan,
    )
    metadata = participant if plan is None else plan._participant(participant)._materialize()
    caller = self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation
    if metadata.caller_activation != caller:
        raise _pin_unavailable()
    admission = custody.admission
    if len(admission.embedding_currentness) > 1:
        raise _pin_unavailable()
    published = admission.provider_currentness._published
    reader = _MemoryParticipantRead(
        home=self._VolatileMemoryProfilePlanCoordinationCapsule__app_home,
        roots=self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots,
        runtime=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
        original=metadata,
        participant=metadata,
        provider=admission.provider_currentness,
        retention=admission.retention_currentness,
        publication=None if published is None else published[0],
    )
    reader.embedding = (
        admission.embedding_currentness[0] if admission.embedding_currentness else None
    )

    def validate(session=None, *, runtime_observation=None, settings_observation=None):
        self._validate_profile_lane_runtime_currentness_after_static(
            custody=custody,
            ordinal=ordinal,
            runtime_observation=runtime_observation,
            storage_session=session,
            settings_observation=settings_observation,
        )

    if storage_session is None:
        if transaction_scope is not None:
            raise _pin_unavailable()
        result = reader.inspect(
            metadata,
            home=reader.home,
            roots=reader.roots,
            runtime=reader.runtime,
            validate=validate,
        )
    else:
        result = reader.inspect_in_session(
            storage_session, scope=transaction_scope, validate=validate
        )
    self._validate_static_custody()
    return result


__all__: tuple[str, ...] = ()


def _profile_embedding_inputs(lane, identity, *, outer_in_session):
    """Capture inert inputs; the child claim owns all live authority reads."""
    from branespace.app.services.models.embedding.bound_operation import _EmbeddingOperationInputs

    from .admission import _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD

    capsule, owner, seal, ordinal = identity
    custody = capsule._profile_lane_admission_custody(
        prepared_owner=owner,
        lane_custody=lane,
        participant_seal=seal,
        ordinal=ordinal,
    )
    seals = custody.admission.embedding_currentness
    if len(seals) != 1 or not callable(outer_in_session):
        raise _pin_unavailable()
    home = capsule._VolatileMemoryProfilePlanCoordinationCapsule__app_home
    roots = capsule._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
    mounted = capsule._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
    runtime = capsule._VolatileMemoryProfilePlanCoordinationCapsule__runtime

    def inspect(session, scope):
        state = outer_in_session(storage_session=session, transaction_scope=scope)
        if state is not None:
            return state
        return lane._revalidate_claimed_semantic_currentness(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=owner,
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            storage_session=session,
            transaction_scope=scope,
        )

    return _EmbeddingOperationInputs(home, roots, runtime, seals[0], inspect)
