from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from inspect import getattr_static
from pathlib import Path
from typing import Any, NoReturn, Protocol

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
    _PreparedMemoryPlanSnapshot,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinState,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _MemoryRuntimeEvidence,
)
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.memory.provider_databases.queries import (
    _PreparedMemoryProfileProviderDatabase,
)
from branespace.app.services.models.embedding.bindings import (
    _ProfileScopedModelEmbeddingBindingCurrentness,
)
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD = object()
_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD = object()
_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD = object()
_MEMORY_PROFILE_PROVIDER_DATABASE_ADMISSION_GUARD = object()
_MEMORY_PROFILE_PROVIDER_DATABASE_ACTIVATION_GUARD = object()
_MEMORY_PROFILE_PROVIDER_DATABASE_TRANSACTION_GUARD = object()

_AdmittedMemoryRecallLane = (
    _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant
)
_AdmittedMemoryObserveLane = (
    _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant
)


class _MemoryProfilePreparedCoordinationOwner(Protocol):
    def _revalidate_profile_lane_execution_owner(
        self,
        *,
        _guard: object,
        lane_custody: object,
    ) -> None: ...


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryProfileLaneAdmission:
    lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane = field(
        repr=False,
        compare=False,
    )
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection
    provider_currentness: _MemoryProviderRuntimeCurrentness = field(repr=False)
    retention_currentness: _MemoryRetentionInferenceCurrentness | None = field(repr=False)
    embedding_currentness: tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...] = field(
        repr=False
    )
    resolver_inspected: bool
    selected_resolver: MemoryActiveGenerationPinResolverReference | None = field(
        repr=False,
        compare=False,
    )
    selected_resolver_callable: Callable[[Any, Any], Any] | None = field(
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        lane_type = type(self.lane)
        selection_type = type(self.selection)
        if selection_type is _MemoryRecallPrebindingSelection:
            expected_lane_types = (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
        elif selection_type is _MemoryObservePrebindingSelection:
            expected_lane_types = (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
        else:
            raise _pin_unavailable()
        if (
            lane_type not in expected_lane_types
            or type(self.provider_currentness) is not _MemoryProviderRuntimeCurrentness
            or (
                self.retention_currentness is not None
                and type(self.retention_currentness) is not _MemoryRetentionInferenceCurrentness
            )
            or (
                selection_type is _MemoryRecallPrebindingSelection
                and self.retention_currentness is not None
            )
            or (
                selection_type is _MemoryObservePrebindingSelection
                and (self.selection.retention_inference is None)
                is not (self.retention_currentness is None)
            )
            or type(self.embedding_currentness) is not tuple
            or any(
                type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
                for seal in self.embedding_currentness
            )
            or type(self.resolver_inspected) is not bool
            or (
                self.selected_resolver is not None
                and type(self.selected_resolver) is not MemoryActiveGenerationPinResolverReference
            )
            or (not self.resolver_inspected and self.selected_resolver is not None)
            or (not self.resolver_inspected and self.selected_resolver_callable is not None)
            or ((self.selected_resolver is None) is not (self.selected_resolver_callable is None))
            or (
                self.selected_resolver is not None
                and object.__getattribute__(self.selected_resolver, "resolver")
                is not self.selected_resolver_callable
            )
            or self.lane.participant.selection.provider_id != self.selection.provider_id
            or (
                lane_type
                in (
                    _MaterializedMemoryRecallParticipant,
                    _MaterializedMemoryObserveParticipant,
                )
                and (not self.resolver_inspected or self.selected_resolver is None)
            )
        ):
            raise _pin_unavailable()
        dependency = self.lane.participant.selection.dependency
        embedding_bindings = tuple(
            embedding.binding
            for embedding in (dependency.query_embedding, dependency.document_embedding)
            if embedding is not None
        )
        if len(embedding_bindings) != len(self.embedding_currentness) or any(
            binding is not seal.binding
            for binding, seal in zip(
                embedding_bindings,
                self.embedding_currentness,
                strict=True,
            )
        ):
            raise _pin_unavailable()


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _MemoryProfileLaneAdmissionCustody:
    admission: _MemoryProfileLaneAdmission = field(repr=False)
    lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane = field(repr=False)
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant = field(
        repr=False
    )
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection = field(
        repr=False
    )
    provider_currentness: _MemoryProviderRuntimeCurrentness = field(repr=False)
    retention_currentness: _MemoryRetentionInferenceCurrentness | None = field(repr=False)
    embedding_currentness: tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...] = field(
        repr=False
    )
    embedding_seals: tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...] = field(repr=False)
    resolver_inspected: bool
    selected_resolver: MemoryActiveGenerationPinResolverReference | None = field(repr=False)
    selected_resolver_callable: Callable[[Any, Any], Any] | None = field(repr=False)
    operation_nonce: str = field(repr=False)
    pin_state: _MemoryActiveGenerationPinState | None = field(repr=False)
    active_pin: _VolatileMemoryActiveGenerationPin | None = field(repr=False)
    semantic_claim: _VolatileMemorySemanticInvocationClaim = field(repr=False)

    def __repr__(self) -> str:
        return "<Memory profile lane-admission custody>"


class _PreparedMemoryProfileProviderDatabaseAdmission:
    """Fieldless token registered to one capsule-owned database preparation."""

    __slots__ = ()

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _MEMORY_PROFILE_PROVIDER_DATABASE_ADMISSION_GUARD:
            raise _pin_unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<prepared Memory profile provider-database admission>"


class _MemoryProfileProviderDatabaseActivationAttempt:
    """Winning activation identity retained only for terminal evidence."""

    __slots__ = ()

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _MEMORY_PROFILE_PROVIDER_DATABASE_ACTIVATION_GUARD:
            raise _pin_unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile provider-database terminal claim>"


class _MemoryProfileProviderDatabaseTransactionAttempt:
    """Opaque identity for one delegated Task-7 transaction unwind."""

    __slots__ = ()

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _MEMORY_PROFILE_PROVIDER_DATABASE_TRANSACTION_GUARD:
            raise _pin_unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile provider-database transaction attempt>"


@dataclass(slots=True, repr=False, eq=False)
class _MemoryProfileProviderDatabaseCustody:
    """Mutable database lifecycle retained exclusively by the plan capsule."""

    token: _PreparedMemoryProfileProviderDatabaseAdmission
    activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt | None
    prepared: _PreparedMemoryProfileProviderDatabase | None
    state: str
    operation: _MemoryProfileProviderDatabaseOperation | None
    snapshot: MemoryProviderDatabaseOperationSnapshot | None
    transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None

    def __repr__(self) -> str:
        return "<Memory profile provider-database custody>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _MemoryProfileAdmissionFence:
    """Exact host, loading generation, caller, and admission-lease custody."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False)
    runtime: PluginRuntimeLoadingResult = field(repr=False)
    caller_activation: ActivatedPluginManifestDigest = field(repr=False)
    admission_lease: _MemoryRecallProfilePlanAdmissionLease | (
        _MemoryObserveProfilePlanAdmissionLease
    ) = field(repr=False)
    host_observations: object | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return "<Memory profile admission fence>"

    def revalidate_host(self):
        """Preparation-only caller; provider/corpus admission uses revalidate."""
        if self.host_observations is None:
            return self.revalidate()
        with self.host_observations.host_runtime(
            self.admission_lease._runtime_publications()
        ) as observed:
            return self.revalidate(runtime_observation=observed)

    def host_runtime(self, publications=()):
        """Hand only the preparation's bounded observation to host validators."""
        return (
            nullcontext(None)
            if self.host_observations is None
            else self.host_observations.host_runtime(
                (*self.admission_lease._runtime_publications(), *publications)
            )
        )

    @contextmanager
    def host_read(self, publications, *, read_settings=True):
        """One admitted snapshot for pure preparation and its settings reads."""
        from branespace.app.services.extensions.runtime.mounted.observations import (
            observe_runtime_publications,
        )

        if not read_settings and self.host_observations is not None:
            with self.host_runtime(publications) as observed:
                if observed is not None:
                    yield None, observed
                    return
        publication = self.runtime._publication_metadata
        if publication is None:
            with observe_runtime_publications(tuple(publications)) as observed:
                yield None, observed
            return
        with (
            publication.storage_provider.phase_session(
                readonly=True, expected_history=publication.history
            ) as owner,
            owner.admitted_read() as (session, _),
            observe_runtime_publications(tuple(publications), storage_session=session) as observed,
        ):
            yield session, observed

    def revalidate(self, *, runtime_observation=None) -> None:
        try:
            if (
                type(self.mounted_runtime) is not MountedPluginRuntime
                or type(self.runtime) is not PluginRuntimeLoadingResult
                or type(self.caller_activation) is not ActivatedPluginManifestDigest
                or type(self.admission_lease)
                not in (
                    _MemoryRecallProfilePlanAdmissionLease,
                    _MemoryObserveProfilePlanAdmissionLease,
                )
            ):
                raise ValueError
            current = self.admission_lease._revalidate_exact_mounted_runtime(
                mounted_runtime=self.mounted_runtime,
                app_home=self.app_home,
                source_roots=self.plugin_source_roots,
                runtime_observation=runtime_observation,
            )
            if (
                current is not self.caller_activation
                or self.mounted_runtime.loading_result is not self.runtime
            ):
                raise ValueError
        except Exception:
            raise _pin_unavailable() from None


def _snapshot_memory_profile_lane_admission_custody(
    admission: _MemoryProfileLaneAdmission,
) -> _MemoryProfileLaneAdmissionCustody:
    if type(admission) is not _MemoryProfileLaneAdmission:
        raise _pin_unavailable()
    admission.__post_init__()
    lane = admission.lane
    lane.__post_init__()
    if type(lane) in (
        _MaterializedMemoryRecallParticipant,
        _MaterializedMemoryObserveParticipant,
    ):
        pin_state = lane.pin_state
        active_pin = lane._active_pin
    elif type(lane) in (
        _CertifiedUnpinnedMemoryRecallParticipant,
        _CertifiedUnpinnedMemoryObserveParticipant,
    ):
        pin_state = None
        active_pin = None
    else:
        raise _pin_unavailable()
    return _MemoryProfileLaneAdmissionCustody(
        admission=admission,
        lane=lane,
        participant=lane.participant,
        selection=admission.selection,
        provider_currentness=admission.provider_currentness,
        retention_currentness=admission.retention_currentness,
        embedding_currentness=admission.embedding_currentness,
        embedding_seals=tuple(admission.embedding_currentness),
        resolver_inspected=admission.resolver_inspected,
        selected_resolver=admission.selected_resolver,
        selected_resolver_callable=admission.selected_resolver_callable,
        operation_nonce=lane.operation_nonce,
        pin_state=pin_state,
        active_pin=active_pin,
        semantic_claim=lane._claim,
    )


def _require_memory_profile_lane_admission_custody_current(
    *,
    admission: _MemoryProfileLaneAdmission,
    custody: _MemoryProfileLaneAdmissionCustody,
    plan_snapshot: _PreparedMemoryPlanSnapshot | None = None,
) -> PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant:
    if (
        type(admission) is not _MemoryProfileLaneAdmission
        or type(custody) is not _MemoryProfileLaneAdmissionCustody
        or admission is not custody.admission
        or admission.lane is not custody.lane
        or admission.selection is not custody.selection
        or admission.provider_currentness is not custody.provider_currentness
        or admission.retention_currentness is not custody.retention_currentness
        or admission.embedding_currentness is not custody.embedding_currentness
        or len(admission.embedding_currentness) != len(custody.embedding_seals)
        or any(
            current is not sealed
            for current, sealed in zip(
                admission.embedding_currentness,
                custody.embedding_seals,
                strict=True,
            )
        )
        or admission.resolver_inspected is not custody.resolver_inspected
        or admission.selected_resolver is not custody.selected_resolver
        or admission.selected_resolver_callable is not custody.selected_resolver_callable
    ):
        raise _pin_unavailable()
    lane = admission.lane
    if (
        lane.participant is not custody.participant
        or lane.operation_nonce != custody.operation_nonce
        or lane._claim is not custody.semantic_claim
    ):
        raise _pin_unavailable()
    if type(lane) in (
        _MaterializedMemoryRecallParticipant,
        _MaterializedMemoryObserveParticipant,
    ):
        if lane.pin_state is not custody.pin_state or lane._active_pin is not custody.active_pin:
            raise _pin_unavailable()
    elif type(lane) in (
        _CertifiedUnpinnedMemoryRecallParticipant,
        _CertifiedUnpinnedMemoryObserveParticipant,
    ):
        if custody.pin_state is not None or custody.active_pin is not None:
            raise _pin_unavailable()
    else:
        raise _pin_unavailable()
    if plan_snapshot is not None:
        if type(plan_snapshot) is not _PreparedMemoryPlanSnapshot:
            raise _pin_unavailable()
        plan_snapshot._participant(custody.participant)
        if admission.selected_resolver is not None and (
            object.__getattribute__(admission.selected_resolver, "resolver")
            is not custody.selected_resolver_callable
        ):
            raise _pin_unavailable()
        if custody.pin_state is None:
            custody.semantic_claim._bind_certified_unpinned_wrapper(
                participant=custody.participant, operation_nonce=custody.operation_nonce
            )
        else:
            custody.semantic_claim._bind_materialized_wrapper(
                participant=custody.participant,
                operation_nonce=custody.operation_nonce,
                pin_state=custody.pin_state,
                active_pin=custody.active_pin,
            )
        return custody.participant
    participant = _require_memory_profile_lane_matches_sealed_selection(admission)
    if participant is not custody.participant:
        raise _pin_unavailable()
    participant.__post_init__()
    return participant


def _require_memory_profile_lane_matches_sealed_selection(
    admission: _MemoryProfileLaneAdmission,
) -> PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant:
    if type(admission) is not _MemoryProfileLaneAdmission:
        raise _pin_unavailable()
    admission.__post_init__()
    lane = admission.lane
    lane.__post_init__()
    participant = lane.participant
    prepared = participant.selection
    selection = admission.selection
    if (
        prepared.provider_id != selection.provider_id
        or prepared.participant_ordinal != selection.participant_ordinal
        or prepared.participant_required is not selection.participant_required
        or prepared.memory_scope is not selection.memory_scope
        or prepared.recipient is not selection.recipient
        or prepared.downstream_flow is not selection.downstream_flow
        or prepared.policy is not selection.policy
        or prepared.limits is not selection.limits
        or prepared.dependency.dependency_id != selection.dependency_id
    ):
        raise _pin_unavailable()
    if type(selection) is _MemoryRecallPrebindingSelection:
        if (
            type(participant) is not PreparedMemoryRecallParticipant
            or type(prepared) is not MemoryRecallParticipantSelection
            or prepared.dependency.memory_capability_name != MEMORY_RECALL_CAPABILITY_NAME
        ):
            raise _pin_unavailable()
    elif type(selection) is _MemoryObservePrebindingSelection:
        if (
            type(participant) is not PreparedMemoryObserveParticipant
            or type(prepared) is not MemoryObserveParticipantSelection
            or prepared.dependency.memory_capability_name != MEMORY_OBSERVE_CAPABILITY_NAME
            or prepared.dependency.retention_inference is not selection.retention_inference
        ):
            raise _pin_unavailable()
    else:
        raise _pin_unavailable()
    return participant


__all__: tuple[str, ...] = ()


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
