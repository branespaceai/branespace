from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from inspect import getattr_static
from pathlib import Path
from threading import RLock
from typing import Any, NoReturn, Protocol
from uuid import uuid4

from branespace.app.services.memory_operations.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinQuery,
    _MemoryActiveGenerationPinResolverContext,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _ResolvedMemoryActiveGenerationPin,
    _revoke_resolved_pin_no_raise,
    _snapshot_prebinding_selection,
    _validate_operation_nonce,
    _validate_pin_result,
    _validate_prebinding_selection,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory_operations.authority_checks import (
    _require_current_memory_observe_authority,
    _require_current_memory_recall_authority,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
    _profile_digest,
)
from branespace.app.services.memory_operations.dtos import (
    MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID,
    MEMORY_LIMITS_PROFILE_SCHEMA_ID,
    MEMORY_POLICY_PROFILE_SCHEMA_ID,
    MEMORY_RECIPIENT_PROFILE_SCHEMA_ID,
    MEMORY_SCOPE_PROFILE_SCHEMA_ID,
    MemoryScopeProfile,
)
from branespace.app.services.memory_operations.execution_profiles import (
    _resolve_memory_observe_execution_profile,
    _resolve_memory_recall_execution_profile,
)
from branespace.app.services.memory_operations.plans import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
    _capture_memory_provider_runtime_currentness,
    _capture_memory_retention_inference_currentness,
    _compose_memory_runtime_evidence,
    _memory_provider_runtime_evidence_from_currentness,
    _MemoryProviderRuntimeCurrentness,
    _MemoryRetentionInferenceCurrentness,
    _MemoryRuntimeEvidence,
    _prepare_memory_observe_profile_participant,
    _prepare_memory_recall_profile_participant,
    _profile_memory_route_source_evidence,
    _require_prepared_memory_profile_participant_current,
    _resolve_memory_prebinding_runtime_evidence,
    _resolve_memory_provider_prebinding_runtime_evidence,
    _revalidate_memory_prebinding_runtime_evidence,
    _revalidate_memory_retention_inference_currentness,
    _source_evidence,
    _source_roots,
    prepare_memory_observe_participant,
    prepare_memory_observe_plan,
    prepare_memory_recall_participant,
    prepare_memory_recall_plan,
)
from branespace.app.services.memory_operations.profile_scoped_callers import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveParticipantCallerSeal,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallParticipantCallerSeal,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory_provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
    _open_memory_profile_provider_database,
)
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.memory_provider_databases.pin_reads import (
    _read_prepared_memory_active_generation_pin_database,
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory_provider_databases.queries import (
    _prepare_memory_active_generation_pin_database,
    _prepare_memory_profile_active_generation_pin_database,
    _prepare_memory_profile_provider_database,
    _prepare_memory_revectorization_active_generation_pin_database,
    _PreparedMemoryActiveGenerationPinDatabase,
    _PreparedMemoryProfileProviderDatabase,
    _revalidate_prepared_memory_active_generation_pin_database,
    _revalidate_prepared_memory_profile_provider_database,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
    _resolve_profile_scoped_model_embedding_operation_binding,
    _revalidate_profile_scoped_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.plugin_settings import (
    PluginSettingsInspectResult,
    PluginSettingsSnapshotResult,
    get_plugin_settings,
)
from branespace.app.services.plugin_settings.commands import (
    resolve_activated_plugin_settings_schema,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)
from branespace.kernel.domain.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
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
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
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

    def __repr__(self) -> str:
        return "<Memory profile admission fence>"

    def revalidate(self) -> None:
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
    participant = _require_memory_profile_lane_matches_sealed_selection(admission)
    if participant is not custody.participant:
        raise _pin_unavailable()
    participant.__post_init__()
    return participant


def _require_memory_profile_database_lane_eligible(
    *,
    custody: _MemoryProfileLaneAdmissionCustody,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody
    | _MemoryObserveProfileLaneExecutionCustody,
    admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
) -> PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant:
    if (
        type(custody) is not _MemoryProfileLaneAdmissionCustody
        or admitted_lane is not custody.lane
        or admitted_lane.operation_nonce != custody.operation_nonce
    ):
        raise _pin_unavailable()
    participant = _require_memory_profile_lane_admission_custody_current(
        admission=custody.admission,
        custody=custody,
    )
    if type(lane_custody) is _MemoryRecallProfileLaneExecutionCustody:
        if (
            type(participant) is not PreparedMemoryRecallParticipant
            or type(admitted_lane)
            not in (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
            or (
                type(admitted_lane) is _MaterializedMemoryRecallParticipant
                and admitted_lane.pin_state is not _MemoryActiveGenerationPinState.ACTIVE
            )
        ):
            raise _pin_unavailable()
    elif type(lane_custody) is _MemoryObserveProfileLaneExecutionCustody:
        if (
            type(participant) is not PreparedMemoryObserveParticipant
            or type(admitted_lane)
            not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            or not _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
        ):
            raise _pin_unavailable()
    else:
        raise _pin_unavailable()
    return participant


def _require_memory_profile_database_cleanup_lane_identity(
    *,
    custody: _MemoryProfileLaneAdmissionCustody,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody
    | _MemoryObserveProfileLaneExecutionCustody,
    admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
) -> None:
    """Validate immutable lane identity without reviving semantic authority."""

    if (
        type(custody) is not _MemoryProfileLaneAdmissionCustody
        or admitted_lane is not custody.lane
        or admitted_lane.participant is not custody.participant
        or admitted_lane.operation_nonce != custody.operation_nonce
    ):
        raise _pin_unavailable()
    participant = custody.participant
    if type(lane_custody) is _MemoryRecallProfileLaneExecutionCustody:
        if type(participant) is not PreparedMemoryRecallParticipant or type(admitted_lane) not in (
            _MaterializedMemoryRecallParticipant,
            _CertifiedUnpinnedMemoryRecallParticipant,
        ):
            raise _pin_unavailable()
    elif type(lane_custody) is _MemoryObserveProfileLaneExecutionCustody:
        if (
            type(participant) is not PreparedMemoryObserveParticipant
            or type(admitted_lane)
            not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            or not _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
        ):
            raise _pin_unavailable()
    else:
        raise _pin_unavailable()


def _validate_memory_profile_provider_database_link(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    prepared: _PreparedMemoryProfileProviderDatabase,
) -> None:
    if type(participant) is PreparedMemoryRecallParticipant:
        capability_name = MEMORY_RECALL_CAPABILITY_NAME
        mode = MemoryProviderDatabaseMode.READ
    elif type(participant) is PreparedMemoryObserveParticipant:
        capability_name = MEMORY_OBSERVE_CAPABILITY_NAME
        mode = MemoryProviderDatabaseMode.WRITE
    else:
        raise _pin_unavailable()
    if (
        type(prepared) is not _PreparedMemoryProfileProviderDatabase
        or type(provider_currentness) is not _MemoryProviderRuntimeCurrentness
        or prepared._app_home != app_home
        or prepared._plugin_source_roots != plugin_source_roots
        or prepared._mounted_runtime is not mounted_runtime
        or prepared._provider_currentness is not provider_currentness
        or prepared._operation_binding_digest != participant.binding.digest
    ):
        raise _pin_unavailable()
    database_binding = prepared.binding
    if type(database_binding) is not MemoryProviderDatabaseBinding:
        raise _pin_unavailable()
    try:
        revalidate_memory_provider_database_binding(database_binding)
    except Exception:
        raise _pin_unavailable() from None
    memory_binding = participant.binding
    provider = memory_binding.payload["provider"]
    contract = memory_binding.payload["contract"]
    if (
        memory_binding.capability_name != capability_name
        or memory_binding.provider_id != participant.provider.provider_id
        or memory_binding.provider_plugin_id != participant.provider.provider_plugin_id
        or memory_binding.payload["provider_database_facet_id"] != MEMORY_PROVIDER_DATABASE_FACET_ID
        or provider["activated_manifest_digest"] != participant.provider_activation.manifest_digest
        or provider["runtime_artifact_revision"]
        != participant.provider_activation.runtime_artifact_revision
        or contract["steward_plugin_id"] != participant.provider_contract.steward_plugin_id
        or contract["contract_id"] != participant.provider_contract.contract_id
        or contract["contract_digest"] != participant.provider_contract.contract_digest
        or database_binding.facet_id != MEMORY_PROVIDER_DATABASE_FACET_ID
        or database_binding.provider_id != memory_binding.provider_id
        or database_binding.provider_plugin_id != memory_binding.provider_plugin_id
        or database_binding.capability_name != capability_name
        or database_binding.contract_steward_plugin_id != contract["steward_plugin_id"]
        or database_binding.contract_id != contract["contract_id"]
        or database_binding.contract_digest != contract["contract_digest"]
        or database_binding.activated_manifest_digest
        != participant.provider_activation.manifest_digest
        or database_binding.runtime_artifact_revision
        != participant.provider_activation.runtime_artifact_revision
        or database_binding.operation_binding_digest != memory_binding.digest
        or database_binding.mode is not mode
    ):
        raise _pin_unavailable()


class _MemoryProfileLaneExecutionCustody:
    """One-shot lane owner minted from exact profile-admission custody."""

    __slots__ = (
        "__capsule",
        "__claim_mode",
        "__lock",
        "__ordinal",
        "__participant_seal",
        "__prepared_owner",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        if type(self) is _MemoryRecallProfileLaneExecutionCustody:
            participant_seal_type = _MemoryRecallParticipantCallerSeal
        elif type(self) is _MemoryObserveProfileLaneExecutionCustody:
            participant_seal_type = _MemoryObserveParticipantCallerSeal
        else:
            raise _pin_unavailable()
        if (
            type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule
            or prepared_owner is None
            or type(participant_seal) is not participant_seal_type
            or type(ordinal) is not int
            or ordinal < 0
        ):
            raise _pin_unavailable()
        self.__capsule = capsule
        self.__prepared_owner = prepared_owner
        self.__participant_seal = participant_seal
        self.__ordinal = ordinal
        self.__claim_mode: str | None = None
        self.__state = "ready"
        self.__lock = RLock()

    def _participant_and_operation_nonce_for_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        str,
    ]:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            self.__revalidate_snapshot(expected_state="ready", expected_claim_mode=None)
            with self.__lock:
                if self.__state != "ready" or self.__claim_mode is not None:
                    raise _pin_unavailable()
                capsule = self.__capsule
                prepared_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
            participant, operation_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self.__revalidate_snapshot(expected_state="ready", expected_claim_mode=None)
            return participant, operation_nonce
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_claimed_for_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
            )
            self.__revalidate_snapshot(
                expected_state="effect_taken",
                expected_claim_mode=expected_claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _admitted_lane_for_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
            )
            self.__revalidate_snapshot(
                expected_state="claimed",
                expected_claim_mode=expected_claim_mode,
            )
            with self.__lock:
                if self.__state != "claimed" or self.__claim_mode != expected_claim_mode:
                    raise _pin_unavailable()
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
                self.__state = "taking_effect"
            lane = capsule._profile_lane_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self.__revalidate_snapshot(
                expected_state="taking_effect",
                expected_claim_mode=expected_claim_mode,
            )
            with self.__lock:
                if self.__state != "taking_effect" or self.__claim_mode != expected_claim_mode:
                    raise _pin_unavailable()
                self.__state = "effect_taken"
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            return lane
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _take_semantic_effect_for_profile_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        operation_nonce: str,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        """Take one pre-snapshotted lane without revalidating its siblings."""

        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            _validate_operation_nonce(operation_nonce)
            if type(self) is _MemoryRecallProfileLaneExecutionCustody:
                claim_mode = "recall"
                participant_type = PreparedMemoryRecallParticipant
            elif type(self) is _MemoryObserveProfileLaneExecutionCustody:
                claim_mode = "observe"
                participant_type = PreparedMemoryObserveParticipant
            else:
                raise _pin_unavailable()
            if type(participant) is not participant_type:
                raise _pin_unavailable()
            with self.__lock:
                if self.__state != "ready" or self.__claim_mode is not None:
                    raise _pin_unavailable()
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_participant, current_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            if current_participant is not participant or current_nonce != operation_nonce:
                raise _pin_unavailable()
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__claim_mode is not None
                    or self.__capsule is not capsule
                    or self.__prepared_owner is not bound_owner
                    or self.__participant_seal is not participant_seal
                    or self.__ordinal != ordinal
                ):
                    raise _pin_unavailable()
                self.__state = "claiming"
                self.__claim_mode = claim_mode
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode=claim_mode,
            )
            with self.__lock:
                if self.__state != "claiming" or self.__claim_mode != claim_mode:
                    raise _pin_unavailable()
                self.__state = "taking_effect"
            admitted_lane = capsule._profile_lane_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self.__lock:
                if self.__state != "taking_effect" or self.__claim_mode != claim_mode:
                    raise _pin_unavailable()
                self.__state = "effect_taken"
            if (
                admitted_lane.participant is not participant
                or admitted_lane.operation_nonce != operation_nonce
            ):
                raise _pin_unavailable()
            return admitted_lane
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _take_persistence_denied_outcome_for_profile_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant: PreparedMemoryObserveParticipant,
        operation_nonce: str,
    ) -> None:
        """Take one pre-snapshotted no-persistence outcome lane."""

        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            _validate_operation_nonce(operation_nonce)
            if (
                type(self) is not _MemoryObserveProfileLaneExecutionCustody
                or type(participant) is not PreparedMemoryObserveParticipant
            ):
                raise _pin_unavailable()
            with self.__lock:
                if self.__state != "ready" or self.__claim_mode is not None:
                    raise _pin_unavailable()
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_participant, current_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            if current_participant is not participant or current_nonce != operation_nonce:
                raise _pin_unavailable()
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__claim_mode is not None
                    or self.__capsule is not capsule
                    or self.__prepared_owner is not bound_owner
                    or self.__participant_seal is not participant_seal
                    or self.__ordinal != ordinal
                ):
                    raise _pin_unavailable()
                self.__state = "claiming"
                self.__claim_mode = "persistence_denied"
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode="persistence_denied",
            )
            with self.__lock:
                if self.__state != "claiming" or self.__claim_mode != "persistence_denied":
                    raise _pin_unavailable()
                self.__state = "taking_outcome"
            outcome_participant, outcome_nonce = capsule._profile_lane_persistence_denied_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self.__lock:
                if self.__state != "taking_outcome" or self.__claim_mode != "persistence_denied":
                    raise _pin_unavailable()
                self.__state = "outcome_taken"
            if outcome_participant is not participant or outcome_nonce != operation_nonce:
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _prepare_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
    ) -> _PreparedMemoryProfileProviderDatabaseAdmission:
        """Mint one opaque database admission under this exact effect custody."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        admission = _PreparedMemoryProfileProviderDatabaseAdmission(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_ADMISSION_GUARD,
        )
        try:
            prepared_result = capsule._prepare_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            if prepared_result is not None:
                raise _pin_unavailable()
            capsule._revalidate_profile_provider_database_admission_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            current_identity = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
            return admission
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise

    def _revalidate_profile_provider_database_admission_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        """Revalidate one registered token without exposing database preparation."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            capsule._revalidate_profile_provider_database_admission_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            current_identity = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise

    def _activate_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        self._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            admitted_lane=admitted_lane,
            admission=admission,
        )

    def _activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> _MemoryProfileProviderDatabaseActivationAttempt:
        """Consume one token while the capsule retains the Task-7 operation."""

        activation_attempt = _MemoryProfileProviderDatabaseActivationAttempt(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_ACTIVATION_GUARD,
        )

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            capsule._activate_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                activation_attempt=activation_attempt,
            )
            return activation_attempt
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise

    def _revalidate_active_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            capsule._revalidate_active_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            current_identity = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise

    def _reserve_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> _MemoryProfileProviderDatabaseTransactionAttempt:
        """Atomically reserve one transaction before the outer facet can close."""

        transaction_attempt = _MemoryProfileProviderDatabaseTransactionAttempt(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_TRANSACTION_GUARD,
        )
        exact_cancellation = False

        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
            )
            with self.__lock:
                if self.__claim_mode != expected_claim_mode:
                    raise _pin_unavailable()
                if self.__state in ("releasing", "spent"):
                    exact_cancellation = True
                    raise _pin_unavailable()
                if self.__state != "effect_taken":
                    raise _pin_unavailable()
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
                reserved = (
                    capsule._reserve_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=bound_owner,
                        lane_custody=self,
                        participant_seal=participant_seal,
                        ordinal=ordinal,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        transaction_attempt=transaction_attempt,
                    )
                )
                if not reserved:
                    exact_cancellation = True
                    raise _pin_unavailable()
            return transaction_attempt
        except _MemoryActiveGenerationPinUnavailable:
            if not exact_cancellation:
                self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _with_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        work: Callable[[Any], Any],
    ) -> Any:
        """Reserve and run one transaction for compatibility with direct hosts."""

        transaction_attempt = (
            self._reserve_profile_provider_database_transaction_for_claimed_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
                admitted_lane=admitted_lane,
                admission=admission,
            )
        )
        return self._with_reserved_profile_provider_database_transaction_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            admitted_lane=admitted_lane,
            admission=admission,
            transaction_attempt=transaction_attempt,
            work=work,
        )

    def _with_reserved_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
        work: Callable[[Any], Any],
    ) -> Any:
        """Run provider work only under an exact capsule-registered reservation."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_reserved_transaction_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
                transaction_attempt=transaction_attempt,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        # Task 7 records known commit/read/rollback/unknown before this call
        # returns or raises. Keep the capsule live on delegated failure so the
        # profile facet can freeze and retain that terminal evidence first.
        try:
            return capsule._with_reserved_profile_provider_database_transaction_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                transaction_attempt=transaction_attempt,
                work=work,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise

    def _profile_provider_database_failure_is_release_owned_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> bool:
        """Classify exact cleanup custody without reviving database authority."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_profile_database_failure_cleanup_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            return capsule._profile_provider_database_failure_is_release_owned_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _close_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        interrupt: bool,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        """Close the capsule-owned Task-7 operation and return content-free evidence."""

        try:
            self.__require_guard(_guard)
            if type(interrupt) is not bool or (
                terminal_claim is not None
                and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
            ):
                raise _pin_unavailable()
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_profile_database_cleanup_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            snapshot = capsule._close_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                interrupt=interrupt,
                terminal_claim=terminal_claim,
            )
            if snapshot is None:
                return None
            return _validate_memory_profile_provider_database_snapshot(snapshot)
        except _MemoryActiveGenerationPinUnavailable:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise
        except Exception:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self.__preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise

    def _require_current_profile_database_authority_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            with self.__lock:
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_claimed_execution_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        """Join caller-supplied composition inputs to the capsule-owned host."""

        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            with self.__lock:
                claim_mode = self.__claim_mode
                if claim_mode in ("recall", "observe"):
                    expected_state = "effect_taken"
                elif claim_mode == "persistence_denied":
                    expected_state = "outcome_taken"
                else:
                    raise _pin_unavailable()
            self.__revalidate_snapshot(
                expected_state=expected_state,
                expected_claim_mode=claim_mode,
            )
            with self.__lock:
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
            capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
            )
            self.__revalidate_snapshot(
                expected_state=expected_state,
                expected_claim_mode=claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_claimed_semantic_currentness(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        """Recheck one claimed semantic lane without sweeping its siblings."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_identity = self.__local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            raise
        except Exception:
            raise _pin_unavailable() from None
        except BaseException:
            raise

    def _revalidate_claimed_persistence_denied_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        """Join one claimed omission outcome to its exact profile host."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self.__local_persistence_denied_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_identity = self.__local_persistence_denied_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            raise
        except Exception:
            raise _pin_unavailable() from None
        except BaseException:
            raise

    def _participant_and_operation_nonce_for_persistence_denied_outcome(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[PreparedMemoryObserveParticipant, str]:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            if type(self) is not _MemoryObserveProfileLaneExecutionCustody:
                raise _pin_unavailable()
            self.__revalidate_snapshot(
                expected_state="claimed",
                expected_claim_mode="persistence_denied",
            )
            with self.__lock:
                if self.__state != "claimed" or self.__claim_mode != "persistence_denied":
                    raise _pin_unavailable()
                capsule = self.__capsule
                bound_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
                self.__state = "taking_outcome"
            participant, operation_nonce = capsule._profile_lane_persistence_denied_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self.__revalidate_snapshot(
                expected_state="taking_outcome",
                expected_claim_mode="persistence_denied",
            )
            with self.__lock:
                if self.__state != "taking_outcome" or self.__claim_mode != "persistence_denied":
                    raise _pin_unavailable()
                self.__state = "outcome_taken"
            self.__revalidate_snapshot(
                expected_state="outcome_taken",
                expected_claim_mode="persistence_denied",
            )
            return participant, operation_nonce
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _release_after_invocation(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            with self.__lock:
                claim_mode = self.__claim_mode
                if claim_mode in ("recall", "observe"):
                    expected_state = "effect_taken"
                elif claim_mode == "persistence_denied":
                    expected_state = "outcome_taken"
                else:
                    raise _pin_unavailable()
                if self.__state != expected_state:
                    raise _pin_unavailable()
                capsule = self.__capsule
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
                self.__state = "releasing"
            capsule._release_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self.__lock:
                if self.__state != "releasing" or self.__claim_mode != claim_mode:
                    raise _pin_unavailable()
                self.__state = "spent"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            capsule = self.__capsule
        capsule._revoke_no_raise()

    def _revoke_from_capsule(self) -> None:
        with self.__lock:
            self.__state = "revoked"

    def _is_exact_capsule_link(
        self,
        *,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> bool:
        with self.__lock:
            return (
                self.__capsule is capsule
                and self.__prepared_owner is prepared_owner
                and self.__participant_seal is participant_seal
                and self.__ordinal == ordinal
            )

    def _claim(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        claim_mode: str,
    ) -> None:
        try:
            self.__require_guard(_guard)
            self.__require_prepared_owner(prepared_owner)
            if type(self) is _MemoryRecallProfileLaneExecutionCustody:
                valid_modes = ("recall",)
            elif type(self) is _MemoryObserveProfileLaneExecutionCustody:
                valid_modes = ("observe", "persistence_denied")
            else:
                raise _pin_unavailable()
            if claim_mode not in valid_modes:
                raise _pin_unavailable()
            self.__revalidate_snapshot(expected_state="ready", expected_claim_mode=None)
            with self.__lock:
                if self.__state != "ready" or self.__claim_mode is not None:
                    raise _pin_unavailable()
                capsule = self.__capsule
                prepared_owner = self.__prepared_owner
                participant_seal = self.__participant_seal
                ordinal = self.__ordinal
                self.__state = "claiming"
                self.__claim_mode = claim_mode
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode=claim_mode,
            )
            with self.__lock:
                if self.__state != "claiming" or self.__claim_mode != claim_mode:
                    raise _pin_unavailable()
                self.__state = "claimed"
            self.__revalidate_snapshot(
                expected_state="claimed",
                expected_claim_mode=claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def __revalidate_snapshot(
        self,
        *,
        expected_state: str,
        expected_claim_mode: str | None,
    ) -> None:
        with self.__lock:
            if self.__state != expected_state or self.__claim_mode != expected_claim_mode:
                raise _pin_unavailable()
            capsule = self.__capsule
            prepared_owner = self.__prepared_owner
            participant_seal = self.__participant_seal
            ordinal = self.__ordinal
        prepared_owner._revalidate_profile_lane_execution_owner(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            lane_custody=self,
        )
        capsule._revalidate_profile_lane_execution_custody(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            lane_custody=self,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        prepared_owner._revalidate_profile_lane_execution_owner(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            lane_custody=self,
        )
        with self.__lock:
            if (
                self.__state != expected_state
                or self.__claim_mode != expected_claim_mode
                or self.__capsule is not capsule
                or self.__prepared_owner is not prepared_owner
                or self.__participant_seal is not participant_seal
                or self.__ordinal != ordinal
            ):
                raise _pin_unavailable()

    def __local_claimed_effect_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        _VolatileMemoryProfilePlanCoordinationCapsule,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Validate exact local custody without making a new semantic admission."""

        self.__require_guard(_guard)
        self.__require_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
        )
        with self.__lock:
            if self.__state != "effect_taken" or self.__claim_mode != expected_claim_mode:
                raise _pin_unavailable()
            return (
                self.__capsule,
                self.__prepared_owner,
                self.__participant_seal,
                self.__ordinal,
            )

    def __local_persistence_denied_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        _VolatileMemoryProfilePlanCoordinationCapsule,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Validate the exact local custody of one omission outcome."""

        self.__require_guard(_guard)
        self.__require_prepared_owner(prepared_owner)
        if type(self) is not _MemoryObserveProfileLaneExecutionCustody:
            raise _pin_unavailable()
        with self.__lock:
            if (
                self.__state != "outcome_taken"
                or self.__claim_mode != "persistence_denied"
                or type(self.__participant_seal) is not _MemoryObserveParticipantCallerSeal
            ):
                raise _pin_unavailable()
            return (
                self.__capsule,
                self.__prepared_owner,
                self.__participant_seal,
                self.__ordinal,
            )

    def __local_reserved_transaction_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
    ) -> tuple[
        _VolatileMemoryProfilePlanCoordinationCapsule,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain only the exact identity of a capsule-registered transaction."""

        self.__require_guard(_guard)
        self.__require_prepared_owner(prepared_owner)
        if type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt:
            raise _pin_unavailable()
        expected_claim_mode = (
            "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
        )
        with self.__lock:
            if (
                self.__state not in ("effect_taken", "releasing", "spent", "revoked")
                or self.__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self.__capsule,
                self.__prepared_owner,
                self.__participant_seal,
                self.__ordinal,
            )

    def __local_profile_database_failure_cleanup_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        _VolatileMemoryProfilePlanCoordinationCapsule,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain exact cleanup ownership without granting a provider operation."""

        self.__require_guard(_guard)
        self.__require_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
        )
        with self.__lock:
            if (
                self.__state not in ("effect_taken", "releasing", "spent", "revoked")
                or self.__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self.__capsule,
                self.__prepared_owner,
                self.__participant_seal,
                self.__ordinal,
            )

    def __local_profile_database_cleanup_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        _VolatileMemoryProfilePlanCoordinationCapsule,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain only exact terminal-evidence retrieval after capsule revocation."""

        self.__require_guard(_guard)
        self.__require_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall" if type(self) is _MemoryRecallProfileLaneExecutionCustody else "observe"
        )
        with self.__lock:
            if (
                self.__state not in ("effect_taken", "releasing", "spent", "revoked")
                or self.__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self.__capsule,
                self.__prepared_owner,
                self.__participant_seal,
                self.__ordinal,
            )

    def __preserve_lane_local_database_failure_or_revoke(
        self,
        *,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        allowed_states: tuple[str, ...],
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None = None,
    ) -> None:
        if not capsule._settle_exact_profile_provider_database_failure_custody(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            lane_custody=self,
            participant_seal=participant_seal,
            ordinal=ordinal,
            admitted_lane=admitted_lane,
            admission=admission,
            allowed_states=allowed_states,
            activation_attempt=activation_attempt,
            terminal_claim=terminal_claim,
            transaction_attempt=transaction_attempt,
        ):
            self._revoke()

    @staticmethod
    def __require_guard(_guard: object) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()

    def __require_prepared_owner(
        self,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        with self.__lock:
            if prepared_owner is not self.__prepared_owner:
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
        return "<Memory profile lane-execution custody>"


class _MemoryRecallProfileLaneExecutionCustody(_MemoryProfileLaneExecutionCustody):
    __slots__ = ()

    def _claim_for_recall_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="recall",
        )


class _MemoryObserveProfileLaneExecutionCustody(_MemoryProfileLaneExecutionCustody):
    __slots__ = ()

    def _claim_for_observe_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="observe",
        )

    def _claim_for_persistence_denied_outcome(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="persistence_denied",
        )


class _VolatileMemoryProfilePlanCoordinationCapsule:
    """One-shot custody transfer for one exact profile-admitted Memory plan."""

    __slots__ = (
        "__admission_custody",
        "__admissions",
        "__app_home",
        "__authority_scope",
        "__binding",
        "__caller_activation",
        "__caller_seal",
        "__final_plan",
        "__lanes",
        "__lane_execution_custodies",
        "__lock",
        "__mounted_runtime",
        "__owner",
        "__plugin_source_roots",
        "__prepared_owner",
        "__profile_provider_database_custody",
        "__participant_seals",
        "__runtime",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        admissions: tuple[_MemoryProfileLaneAdmission, ...],
    ) -> None:
        if _guard is not _MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD:
            raise _pin_unavailable()
        self.__app_home = app_home
        self.__authority_scope: object | None = None
        self.__binding: object | None = None
        self.__plugin_source_roots = plugin_source_roots
        self.__mounted_runtime = mounted_runtime
        self.__runtime = runtime
        self.__caller_activation = caller_activation
        self.__caller_seal: object | None = None
        self.__final_plan = final_plan
        self.__admissions = admissions
        self.__admission_custody = tuple(
            _snapshot_memory_profile_lane_admission_custody(admission) for admission in admissions
        )
        self.__owner: object | None = None
        self.__prepared_owner: _MemoryProfilePreparedCoordinationOwner | None = None
        self.__profile_provider_database_custody: list[
            _MemoryProfileProviderDatabaseCustody | None
        ] = [None] * len(admissions)
        self.__participant_seals: object | None = None
        self.__lanes: object | None = None
        self.__lane_execution_custodies: object | None = None
        self.__state = "unbound"
        self.__lock = RLock()
        self.__validate_static_custody()

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
    ) -> None:
        try:
            with self.__lock:
                if (
                    self.__state != "unbound"
                    or type(admitted_plan)
                    not in (
                        _AdmittedMemoryRecallProfilePlan,
                        _AdmittedMemoryObserveProfilePlan,
                    )
                    or self.__owner is not None
                    or self.__lanes is not None
                    or final_plan is not self.__final_plan
                ):
                    self.__state = "revoked"
                    raise _pin_unavailable()
                self.__validate_static_custody()
                if len(lanes) != len(self.__admissions) or any(
                    lane is not admission.lane
                    for lane, admission in zip(lanes, self.__admissions, strict=True)
                ):
                    self.__state = "revoked"
                    raise _pin_unavailable()
                for custody in self.__admission_custody:
                    custody.semantic_claim._claim_for_semantic_invocation()
                self.__owner = admitted_plan
                self.__lanes = lanes
                self.__state = "ready"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _take_for_profile_coordination(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        try:
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__owner is not admitted_plan
                    or type(lanes) is not tuple
                    or lanes is not self.__lanes
                    or object.__getattribute__(admitted_plan, "plan") is not final_plan
                    or object.__getattribute__(admitted_plan, "lanes") is not lanes
                    or app_home != self.__app_home
                    or plugin_source_roots != self.__plugin_source_roots
                    or mounted_runtime is not self.__mounted_runtime
                    or runtime is not self.__runtime
                    or caller_activation is not self.__caller_activation
                    or final_plan is not self.__final_plan
                ):
                    self.__state = "revoked"
                    raise _pin_unavailable()
                self.__validate_static_custody()
                self.__state = "transferred"
                return self
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revalidate_for_profile_authority(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Recheck a ready profile without transferring semantic custody."""

        try:
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__owner is not admitted_plan
                    or type(lanes) is not tuple
                    or lanes is not self.__lanes
                    or object.__getattribute__(admitted_plan, "plan") is not final_plan
                    or object.__getattribute__(admitted_plan, "lanes") is not lanes
                    or final_plan is not self.__final_plan
                ):
                    raise _pin_unavailable()
            self.__validate_static_custody()
            self.__validate_runtime_currentness()
            self.__validate_static_custody()
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__owner is not admitted_plan
                    or self.__lanes is not lanes
                    or self.__final_plan is not final_plan
                ):
                    raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _join_finalized_profile_caller(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        try:
            with self.__lock:
                if (
                    self.__state != "transferred"
                    or self.__binding is not None
                    or self.__authority_scope is not None
                    or self.__prepared_owner is not None
                    or self.__caller_seal is not None
                    or self.__participant_seals is not None
                ):
                    raise _pin_unavailable()
                final_plan = self.__final_plan
            self.__validate_finalized_profile_caller(
                final_plan=final_plan,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            self.__validate_runtime_currentness()
            self.__validate_finalized_profile_caller(
                final_plan=final_plan,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            with self.__lock:
                if (
                    self.__state != "transferred"
                    or self.__final_plan is not final_plan
                    or self.__binding is not None
                    or self.__authority_scope is not None
                    or self.__prepared_owner is not None
                    or self.__caller_seal is not None
                    or self.__participant_seals is not None
                ):
                    raise _pin_unavailable()
                self.__binding = binding
                self.__authority_scope = authority_scope
                self.__caller_seal = caller_seal
                self.__participant_seals = participant_seals
                self.__state = "joined"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise
        except Exception:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise

    def _revalidate_joined_profile_coordination(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        try:
            self.__revalidate_profile_coordination_snapshot(
                expected_state="joined",
                prepared_owner=None,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _bind_prepared_profile_coordination(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        try:
            if (
                _guard is not _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD
                or prepared_owner is None
            ):
                raise _pin_unavailable()
            self.__revalidate_profile_coordination_snapshot(
                expected_state="joined",
                prepared_owner=None,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            with self.__lock:
                if (
                    self.__state != "joined"
                    or self.__prepared_owner is not None
                    or self.__lane_execution_custodies is not None
                    or self.__binding is not binding
                    or self.__authority_scope is not authority_scope
                    or self.__caller_seal is not caller_seal
                    or self.__participant_seals is not participant_seals
                ):
                    raise _pin_unavailable()
                if type(self.__final_plan) is PreparedMemoryRecallPlan:
                    lane_custody_type = _MemoryRecallProfileLaneExecutionCustody
                elif type(self.__final_plan) is PreparedMemoryObservePlan:
                    lane_custody_type = _MemoryObserveProfileLaneExecutionCustody
                else:
                    raise _pin_unavailable()
                lane_execution_custodies = tuple(
                    lane_custody_type(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        capsule=self,
                        prepared_owner=prepared_owner,
                        participant_seal=participant_seal,
                        ordinal=ordinal,
                    )
                    for ordinal, participant_seal in enumerate(participant_seals)
                )
                self.__prepared_owner = prepared_owner
                self.__lane_execution_custodies = lane_execution_custodies
                self.__state = "prepared"
            self.__revalidate_profile_coordination_snapshot(
                expected_state="prepared",
                prepared_owner=prepared_owner,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _ordered_profile_lane_execution_custodies(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> (
        tuple[_MemoryRecallProfileLaneExecutionCustody, ...]
        | tuple[_MemoryObserveProfileLaneExecutionCustody, ...]
    ):
        try:
            if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
                raise _pin_unavailable()
            self.__revalidate_profile_coordination_snapshot(
                expected_state="prepared",
                prepared_owner=prepared_owner,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            with self.__lock:
                lane_custodies = self.__lane_execution_custodies
                if type(lane_custodies) is not tuple:
                    raise _pin_unavailable()
                return lane_custodies
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revalidate_profile_lane_execution_custody(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        binding, authority_scope, caller_seal, participant_seals = (
            self.__profile_lane_outer_evidence(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
        )
        self.__revalidate_profile_coordination_snapshot(
            expected_state="prepared",
            prepared_owner=prepared_owner,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )

    def _revalidate_profile_lane_execution_owner_link(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        with self.__lock:
            lane_custodies = self.__lane_execution_custodies
            participant_seals = self.__participant_seals
            if (
                self.__state != "prepared"
                or self.__prepared_owner is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or len(lane_custodies) != len(participant_seals)
            ):
                raise _pin_unavailable()
            matches = tuple(
                ordinal
                for ordinal, candidate in enumerate(lane_custodies)
                if candidate is lane_custody
            )
        if len(matches) != 1:
            raise _pin_unavailable()
        ordinal = matches[0]
        self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seals[ordinal],
            ordinal=ordinal,
        )
        self.__validate_static_custody()

    def _revalidate_profile_lane_execution_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        binding, authority_scope, caller_seal, participant_seals = (
            self.__profile_lane_outer_evidence(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
        )
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
        )
        try:
            resolved_home = resolve_home(app_home)
            if (
                type(plugin_source_roots) is not tuple
                or not plugin_source_roots
                or any(not isinstance(root, Path) for root in plugin_source_roots)
            ):
                raise ValueError
            resolved_roots = tuple(root.resolve() for root in plugin_source_roots)
        except Exception:
            raise _pin_unavailable() from None
        with self.__lock:
            owned_roots = tuple(root.resolve() for root in self.__plugin_source_roots)
            final_plan = self.__final_plan
            if (
                resolved_home != self.__app_home
                or resolved_roots != owned_roots
                or mounted_runtime is not self.__mounted_runtime
                or mounted_runtime.loading_result is not self.__runtime
            ):
                raise _pin_unavailable()
        self.__validate_finalized_profile_caller(
            final_plan=final_plan,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        self.__validate_finalized_profile_caller(
            final_plan=final_plan,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        current_custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        with self.__lock:
            if (
                resolved_home != self.__app_home
                or resolved_roots != owned_roots
                or mounted_runtime is not self.__mounted_runtime
                or mounted_runtime.loading_result is not self.__runtime
                or self.__final_plan is not final_plan
            ):
                raise _pin_unavailable()

    def _profile_lane_fanout_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[
        PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        str,
    ]:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
        )
        return participant, custody.operation_nonce

    def _claim_profile_lane_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        claim_mode: str,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
        )
        if type(lane_custody) is _MemoryRecallProfileLaneExecutionCustody:
            if claim_mode != "recall" or type(participant) is not PreparedMemoryRecallParticipant:
                raise _pin_unavailable()
        elif type(lane_custody) is _MemoryObserveProfileLaneExecutionCustody:
            if type(participant) is not PreparedMemoryObserveParticipant:
                raise _pin_unavailable()
            persistence_admitted = _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
            if (claim_mode == "observe") is not persistence_admitted or claim_mode not in (
                "observe",
                "persistence_denied",
            ):
                raise _pin_unavailable()
        else:
            raise _pin_unavailable()

    def _profile_lane_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = custody.participant
        if type(lane_custody) is _MemoryRecallProfileLaneExecutionCustody:
            if type(participant) is not PreparedMemoryRecallParticipant:
                raise _pin_unavailable()
        elif type(lane_custody) is _MemoryObserveProfileLaneExecutionCustody:
            if (
                type(participant) is not PreparedMemoryObserveParticipant
                or not _resolve_memory_observe_execution_profile(
                    participant=participant
                ).persistence_admitted
            ):
                raise _pin_unavailable()
        else:
            raise _pin_unavailable()
        return custody.lane

    def _prepare_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        if type(admission) is not _PreparedMemoryProfileProviderDatabaseAdmission:
            raise _pin_unavailable()
        database_custody = _MemoryProfileProviderDatabaseCustody(
            token=admission,
            activation_attempt=None,
            prepared=None,
            state="preparing",
            operation=None,
            snapshot=None,
            transaction_attempt=None,
        )
        with self.__lock:
            if (
                self.__state != "prepared"
                or self.__profile_provider_database_custody[ordinal] is not None
            ):
                raise _pin_unavailable()
            self.__profile_provider_database_custody[ordinal] = database_custody
            app_home = self.__app_home
            plugin_source_roots = self.__plugin_source_roots
            mounted_runtime = self.__mounted_runtime
            runtime = self.__runtime
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        if mounted_runtime.loading_result is not runtime:
            raise _pin_unavailable()
        prepared = _prepare_memory_profile_provider_database(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=custody.provider_currentness,
            operation_binding_digest=participant.binding.digest,
        )
        _revalidate_prepared_memory_profile_provider_database(prepared)
        _validate_memory_profile_provider_database_link(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=custody.provider_currentness,
            participant=participant,
            prepared=prepared,
        )
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        current_custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody or mounted_runtime.loading_result is not runtime:
            raise _pin_unavailable()
        with self.__lock:
            if (
                self.__state != "prepared"
                or self.__profile_provider_database_custody[ordinal] is not database_custody
                or database_custody.token is not admission
                or database_custody.activation_attempt is not None
                or database_custody.prepared is not None
                or database_custody.state != "preparing"
                or database_custody.operation is not None
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not None
            ):
                raise _pin_unavailable()
            database_custody.prepared = prepared
            database_custody.state = "prepared"
        self._revalidate_profile_provider_database_admission_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
            admitted_lane=admitted_lane,
            admission=admission,
        )

    def _revalidate_profile_provider_database_admission_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                self.__state != "prepared"
                or type(admission) is not _PreparedMemoryProfileProviderDatabaseAdmission
                or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
                or database_custody.activation_attempt is not None
                or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                or database_custody.state != "prepared"
                or database_custody.operation is not None
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not None
            ):
                raise _pin_unavailable()
            prepared = database_custody.prepared
            app_home = self.__app_home
            plugin_source_roots = self.__plugin_source_roots
            mounted_runtime = self.__mounted_runtime
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        _revalidate_prepared_memory_profile_provider_database(prepared)
        _validate_memory_profile_provider_database_link(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=custody.provider_currentness,
            participant=participant,
            prepared=prepared,
        )
        current_custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        with self.__lock:
            if (
                self.__state != "prepared"
                or self.__profile_provider_database_custody[ordinal] is not database_custody
                or database_custody.token is not admission
                or database_custody.activation_attempt is not None
                or database_custody.prepared is not prepared
                or database_custody.state != "prepared"
                or database_custody.operation is not None
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not None
            ):
                raise _pin_unavailable()

    def _activate_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt,
    ) -> None:
        if (
            _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or type(activation_attempt) is not _MemoryProfileProviderDatabaseActivationAttempt
        ):
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                self.__state != "prepared"
                or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
                or database_custody.activation_attempt is not None
                or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                or database_custody.state != "prepared"
                or database_custody.operation is not None
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not None
            ):
                raise _pin_unavailable()
            prepared = database_custody.prepared
            database_custody.activation_attempt = activation_attempt
            database_custody.state = "consuming"
            app_home = self.__app_home
            plugin_source_roots = self.__plugin_source_roots
            mounted_runtime = self.__mounted_runtime
        operation: _MemoryProfileProviderDatabaseOperation | None = None
        try:
            self._require_current_profile_database_authority_for_claimed_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self.__validate_profile_lane_runtime_currentness(
                custody=custody,
                ordinal=ordinal,
            )
            _revalidate_prepared_memory_profile_provider_database(prepared)
            _validate_memory_profile_provider_database_link(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                provider_currentness=custody.provider_currentness,
                participant=participant,
                prepared=prepared,
            )
            operation = _open_memory_profile_provider_database(prepared)
            operation.__enter__()
            current_custody = self.__profile_lane_admission_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self.__validate_profile_lane_runtime_currentness(
                custody=custody,
                ordinal=ordinal,
            )
            if current_custody is not custody:
                raise _pin_unavailable()
            with self.__lock:
                if (
                    self.__state != "prepared"
                    or self.__profile_provider_database_custody[ordinal] is not database_custody
                    or database_custody.token is not admission
                    or database_custody.activation_attempt is not activation_attempt
                    or database_custody.prepared is not prepared
                    or database_custody.state != "consuming"
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or database_custody.transaction_attempt is not None
                ):
                    raise _pin_unavailable()
                database_custody.operation = operation
                database_custody.state = "active"
        except BaseException:
            _interrupt_profile_provider_database_operation_no_raise(operation)
            raise

    def _revalidate_active_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None = None,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD or (
            transaction_attempt is not None
            and type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt
        ):
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                self.__state != "prepared"
                or type(admission) is not _PreparedMemoryProfileProviderDatabaseAdmission
                or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
                or type(database_custody.activation_attempt)
                is not _MemoryProfileProviderDatabaseActivationAttempt
                or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                or database_custody.state != "active"
                or type(database_custody.operation) is not _MemoryProfileProviderDatabaseOperation
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not transaction_attempt
            ):
                raise _pin_unavailable()
            prepared = database_custody.prepared
            operation = database_custody.operation
            app_home = self.__app_home
            plugin_source_roots = self.__plugin_source_roots
            mounted_runtime = self.__mounted_runtime
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        _revalidate_prepared_memory_profile_provider_database(prepared)
        _validate_memory_profile_provider_database_link(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            provider_currentness=custody.provider_currentness,
            participant=participant,
            prepared=prepared,
        )
        current_custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        with self.__lock:
            if (
                self.__state != "prepared"
                or self.__profile_provider_database_custody[ordinal] is not database_custody
                or database_custody.token is not admission
                or type(database_custody.activation_attempt)
                is not _MemoryProfileProviderDatabaseActivationAttempt
                or database_custody.prepared is not prepared
                or database_custody.state != "active"
                or database_custody.operation is not operation
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not transaction_attempt
            ):
                raise _pin_unavailable()

    def _reserve_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
    ) -> bool:
        """Register an exact attempt or prove that terminal cleanup already won."""

        if (
            _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt
        ):
            raise _pin_unavailable()
        with self.__lock:
            custody = self.__profile_lane_admission_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            _require_memory_profile_database_lane_eligible(
                custody=custody,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
            )
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                self.__state != "prepared"
                or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
                or type(database_custody.activation_attempt)
                is not _MemoryProfileProviderDatabaseActivationAttempt
            ):
                raise _pin_unavailable()
            current_transaction_attempt = database_custody.transaction_attempt
            if current_transaction_attempt is not None and (
                type(current_transaction_attempt)
                is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if database_custody.state in ("active", "closing"):
                if (
                    type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
                if database_custody.state == "closing" or current_transaction_attempt is not None:
                    return False
                database_custody.transaction_attempt = transaction_attempt
                return True
            if database_custody.state == "closed":
                if (
                    database_custody.prepared is not None
                    or database_custody.operation is not None
                    or type(database_custody.snapshot)
                    is not MemoryProviderDatabaseOperationSnapshot
                ):
                    raise _pin_unavailable()
                _validate_memory_profile_provider_database_snapshot(database_custody.snapshot)
                return False
            raise _pin_unavailable()

    def _with_reserved_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
        work: Callable[[Any], Any],
    ) -> Any:
        if (
            _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt
        ):
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                self.__state != "prepared"
                or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
                or type(database_custody.activation_attempt)
                is not _MemoryProfileProviderDatabaseActivationAttempt
                or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                or database_custody.state != "active"
                or type(database_custody.operation) is not _MemoryProfileProviderDatabaseOperation
                or database_custody.snapshot is not None
                or database_custody.transaction_attempt is not transaction_attempt
            ):
                raise _pin_unavailable()
            operation = database_custody.operation
        self._require_current_profile_database_authority_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        self._revalidate_active_profile_provider_database_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
            admitted_lane=admitted_lane,
            admission=admission,
            transaction_attempt=transaction_attempt,
        )
        result = operation.provider_context.with_transaction(work)
        with self.__lock:
            if (
                self.__state != "prepared"
                or self.__profile_provider_database_custody[ordinal] is not database_custody
                or database_custody.token is not admission
                or database_custody.transaction_attempt is not transaction_attempt
            ):
                raise _pin_unavailable()
            if database_custody.state == "active":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not operation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "closing":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not operation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
                # A concurrent close may already have frozen this session as
                # rolled back or outcome-unknown. Terminal evidence wins over
                # a provider callback result until close publication settles.
                raise _pin_unavailable()
            elif database_custody.state == "closed":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or database_custody.prepared is not None
                    or database_custody.operation is not None
                    or type(database_custody.snapshot)
                    is not MemoryProviderDatabaseOperationSnapshot
                ):
                    raise _pin_unavailable()
                _validate_memory_profile_provider_database_snapshot(database_custody.snapshot)
                raise _pin_unavailable()
            else:
                raise _pin_unavailable()
            database_custody.transaction_attempt = None
        return result

    def _profile_provider_database_failure_is_release_owned_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> bool:
        """Return whether exact lane release, rather than the facet, owns cleanup."""

        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_database_cleanup_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_database_cleanup_lane_identity(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
            ):
                raise _pin_unavailable()
            activation_attempt = database_custody.activation_attempt
            prepared = database_custody.prepared
            operation = database_custody.operation
            snapshot = database_custody.snapshot
            transaction_attempt = database_custody.transaction_attempt
            if transaction_attempt is not None and (
                type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if self.__state == "prepared":
                if database_custody.state in ("active", "closing"):
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or type(prepared) is not _PreparedMemoryProfileProviderDatabase
                        or type(operation) is not _MemoryProfileProviderDatabaseOperation
                        or snapshot is not None
                    ):
                        raise _pin_unavailable()
                    return False
                if database_custody.state == "closed":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return False
                if database_custody.state == "releasing":
                    if type(
                        activation_attempt
                    ) is not _MemoryProfileProviderDatabaseActivationAttempt or not (
                        (
                            type(prepared) is _PreparedMemoryProfileProviderDatabase
                            and type(operation) is _MemoryProfileProviderDatabaseOperation
                            and snapshot is None
                        )
                        or (
                            prepared is None
                            and operation is None
                            and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                        )
                    ):
                        raise _pin_unavailable()
                    if snapshot is not None:
                        _validate_memory_profile_provider_database_snapshot(snapshot)
                    return True
                if database_custody.state == "spent_pending_transaction":
                    if (
                        activation_attempt is not None
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                        or type(transaction_attempt)
                        is not _MemoryProfileProviderDatabaseTransactionAttempt
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return True
                if database_custody.state == "spent":
                    if any(
                        item is not None
                        for item in (
                            activation_attempt,
                            prepared,
                            operation,
                            snapshot,
                            transaction_attempt,
                        )
                    ):
                        raise _pin_unavailable()
                    return True
                raise _pin_unavailable()
            if self.__state in ("revoking", "revoked"):
                if database_custody.state == "revoking":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or type(operation) is not _MemoryProfileProviderDatabaseOperation
                        or snapshot is not None
                        or transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    return False
                if database_custody.state == "revoked_closed":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                        or transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return False
            raise _pin_unavailable()

    def _close_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        interrupt: bool,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        if (
            type(interrupt) is not bool
            or _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or (
                terminal_claim is not None
                and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
            )
        ):
            raise _pin_unavailable()
        custody = self.__profile_lane_database_cleanup_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_database_cleanup_lane_identity(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if (
                type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
            ):
                raise _pin_unavailable()
            capsule_state = self.__state
            winning_claim = database_custody.activation_attempt
            current_transaction_attempt = database_custody.transaction_attempt
            if (
                current_transaction_attempt is not None
                and type(current_transaction_attempt)
                is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if capsule_state == "prepared":
                if database_custody.state == "releasing":
                    if (
                        type(winning_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
                        or (terminal_claim is not None and terminal_claim is not winning_claim)
                        or not (
                            (
                                type(database_custody.prepared)
                                is _PreparedMemoryProfileProviderDatabase
                                and type(database_custody.operation)
                                is _MemoryProfileProviderDatabaseOperation
                                and database_custody.snapshot is None
                            )
                            or (
                                database_custody.prepared is None
                                and database_custody.operation is None
                                and type(database_custody.snapshot)
                                is MemoryProviderDatabaseOperationSnapshot
                            )
                        )
                    ):
                        raise _pin_unavailable()
                    if database_custody.snapshot is not None:
                        _validate_memory_profile_provider_database_snapshot(
                            database_custody.snapshot
                        )
                    return None
                if database_custody.state == "spent_pending_transaction":
                    if (
                        winning_claim is not None
                        or database_custody.prepared is not None
                        or database_custody.operation is not None
                        or type(database_custody.snapshot)
                        is not MemoryProviderDatabaseOperationSnapshot
                        or type(current_transaction_attempt)
                        is not _MemoryProfileProviderDatabaseTransactionAttempt
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(database_custody.snapshot)
                    return None
                if database_custody.state == "spent":
                    if any(
                        item is not None
                        for item in (
                            winning_claim,
                            database_custody.prepared,
                            database_custody.operation,
                            database_custody.snapshot,
                            current_transaction_attempt,
                        )
                    ):
                        raise _pin_unavailable()
                    return None
                if type(winning_claim) is not _MemoryProfileProviderDatabaseActivationAttempt:
                    raise _pin_unavailable()
                if (terminal_claim is not None and terminal_claim is not winning_claim) or (
                    type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.state not in ("active", "closing")
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
                database_custody.state = "closing"
            elif capsule_state in ("revoking", "revoked"):
                if terminal_claim is not winning_claim:
                    raise _pin_unavailable()
                if database_custody.state == "revoked_closed":
                    if (
                        database_custody.prepared is not None
                        or database_custody.operation is not None
                        or database_custody.transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    return _validate_memory_profile_provider_database_snapshot(
                        database_custody.snapshot
                    )
                if (
                    database_custody.state != "revoking"
                    or database_custody.prepared is not None
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                    or database_custody.transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            else:
                raise _pin_unavailable()
            operation = database_custody.operation
        try:
            validated: MemoryProviderDatabaseOperationSnapshot | None = None
            if capsule_state != "prepared":
                with suppress(BaseException):
                    validated = _validate_memory_profile_provider_database_snapshot(
                        operation.snapshot
                    )
            if validated is None:
                snapshot = (
                    operation.interrupt_and_revoke()
                    if interrupt or capsule_state != "prepared"
                    else operation.freeze_and_revoke()
                )
                validated = _validate_memory_profile_provider_database_snapshot(snapshot)
            with self.__lock:
                if (
                    self.__profile_provider_database_custody[ordinal] is database_custody
                    and database_custody.token is admission
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.state in ("closing", "revoking")
                    and database_custody.operation is operation
                    and database_custody.snapshot is None
                ):
                    database_custody.prepared = None
                    database_custody.operation = None
                    database_custody.snapshot = validated
                    database_custody.state = (
                        "closed" if self.__state == "prepared" else "revoked_closed"
                    )
                elif (
                    self.__profile_provider_database_custody[ordinal] is database_custody
                    and database_custody.token is admission
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.state in ("closed", "revoked_closed")
                    and database_custody.prepared is None
                    and database_custody.operation is None
                ):
                    validated = _validate_memory_profile_provider_database_snapshot(
                        database_custody.snapshot
                    )
            return validated
        except BaseException:
            _interrupt_profile_provider_database_operation_no_raise(operation)
            raise

    def _require_current_profile_database_authority_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
        )
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        if type(participant) is PreparedMemoryRecallParticipant:
            _require_current_memory_recall_authority(
                app_home=self.__app_home,
                participant=participant,
            )
        elif type(participant) is PreparedMemoryObserveParticipant:
            _require_current_memory_observe_authority(
                app_home=self.__app_home,
                participant=participant,
            )
        else:
            raise _pin_unavailable()
        current_custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self.__validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )

    def _profile_lane_persistence_denied_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[PreparedMemoryObserveParticipant, str]:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = custody.participant
        if (
            type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            or type(participant) is not PreparedMemoryObserveParticipant
            or _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
        ):
            raise _pin_unavailable()
        return participant, custody.operation_nonce

    def _release_profile_lane_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        self.__release_profile_provider_database_custody(ordinal=ordinal)
        _revoke_admitted_lanes_no_raise((custody.lane,))

    def _settle_exact_profile_provider_database_failure_custody(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        allowed_states: tuple[str, ...],
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt | None,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None,
    ) -> bool:
        """Atomically classify a lane-local failure and consume unwind custody."""

        try:
            if (
                _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
                or type(admission) is not _PreparedMemoryProfileProviderDatabaseAdmission
                or (
                    activation_attempt is not None
                    and type(activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                )
                or (
                    terminal_claim is not None
                    and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
                )
                or (
                    transaction_attempt is not None
                    and type(transaction_attempt)
                    is not _MemoryProfileProviderDatabaseTransactionAttempt
                )
                or sum(
                    item is not None
                    for item in (activation_attempt, terminal_claim, transaction_attempt)
                )
                > 1
                or type(allowed_states) is not tuple
                or not allowed_states
                or any(
                    type(state) is not str
                    or state
                    not in (
                        "preparing",
                        "prepared",
                        "consuming",
                        "active",
                        "closing",
                        "closed",
                        "releasing",
                        "spent_pending_transaction",
                    )
                    for state in allowed_states
                )
            ):
                return False
            custody = self.__profile_lane_database_cleanup_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            _require_memory_profile_database_cleanup_lane_identity(
                custody=custody,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
            )
            with self.__lock:
                database_custody = self.__profile_provider_database_custody[ordinal]
                if (
                    self.__state != "prepared"
                    or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                    or database_custody.token is not admission
                    or database_custody.state not in allowed_states
                ):
                    return False
                state = database_custody.state
                current_activation_attempt = database_custody.activation_attempt
                prepared = database_custody.prepared
                operation = database_custody.operation
                snapshot = database_custody.snapshot
                current_transaction_attempt = database_custody.transaction_attempt
                if state == "preparing":
                    return (
                        activation_attempt is None
                        and terminal_claim is None
                        and transaction_attempt is None
                        and current_activation_attempt is None
                        and current_transaction_attempt is None
                        and prepared is None
                        and operation is None
                        and snapshot is None
                    )
                if state == "prepared":
                    return (
                        activation_attempt is None
                        and terminal_claim is None
                        and transaction_attempt is None
                        and current_activation_attempt is None
                        and current_transaction_attempt is None
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and operation is None
                        and snapshot is None
                    )
                if state == "consuming":
                    return (
                        terminal_claim is None
                        and transaction_attempt is None
                        and type(activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and current_activation_attempt is activation_attempt
                        and current_transaction_attempt is None
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and operation is None
                        and snapshot is None
                    )
                if state in ("active", "closing"):
                    if transaction_attempt is not None:
                        transaction_is_exact = current_transaction_attempt is transaction_attempt
                    elif terminal_claim is not None:
                        transaction_is_exact = (
                            current_transaction_attempt is None
                            or type(current_transaction_attempt)
                            is _MemoryProfileProviderDatabaseTransactionAttempt
                        )
                    else:
                        transaction_is_exact = current_transaction_attempt is None
                    valid = (
                        activation_attempt is None
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and (terminal_claim is None or terminal_claim is current_activation_attempt)
                        and transaction_is_exact
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and type(operation) is _MemoryProfileProviderDatabaseOperation
                        and snapshot is None
                    )
                    if valid and transaction_attempt is not None:
                        database_custody.transaction_attempt = None
                    return valid
                if state == "releasing":
                    valid = (
                        activation_attempt is None
                        and terminal_claim is None
                        and type(transaction_attempt)
                        is _MemoryProfileProviderDatabaseTransactionAttempt
                        and current_transaction_attempt is transaction_attempt
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and (
                            (
                                type(prepared) is _PreparedMemoryProfileProviderDatabase
                                and type(operation) is _MemoryProfileProviderDatabaseOperation
                                and snapshot is None
                            )
                            or (
                                prepared is None
                                and operation is None
                                and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                            )
                        )
                    )
                    if valid:
                        if snapshot is not None:
                            _validate_memory_profile_provider_database_snapshot(snapshot)
                        database_custody.transaction_attempt = None
                    return valid
                if state == "closed":
                    valid = (
                        activation_attempt is None
                        and terminal_claim is None
                        and type(transaction_attempt)
                        is _MemoryProfileProviderDatabaseTransactionAttempt
                        and current_transaction_attempt is transaction_attempt
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and prepared is None
                        and operation is None
                        and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                    )
                    if valid:
                        _validate_memory_profile_provider_database_snapshot(snapshot)
                        database_custody.transaction_attempt = None
                    return valid
                if state != "spent_pending_transaction":
                    return False
                valid = (
                    activation_attempt is None
                    and terminal_claim is None
                    and type(transaction_attempt)
                    is _MemoryProfileProviderDatabaseTransactionAttempt
                    and current_transaction_attempt is transaction_attempt
                    and current_activation_attempt is None
                    and prepared is None
                    and operation is None
                    and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                )
                if valid:
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    database_custody.transaction_attempt = None
                    database_custody.snapshot = None
                    database_custody.state = "spent"
                return valid
        except BaseException:
            return False

    def __release_profile_provider_database_custody(self, *, ordinal: int) -> None:
        with self.__lock:
            database_custody = self.__profile_provider_database_custody[ordinal]
            if database_custody is None:
                return
            if type(database_custody) is not _MemoryProfileProviderDatabaseCustody:
                raise _pin_unavailable()
            transaction_attempt = database_custody.transaction_attempt
            if (
                transaction_attempt is not None
                and type(transaction_attempt)
                is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if database_custody.state == "preparing":
                if (
                    database_custody.activation_attempt is not None
                    or database_custody.prepared is not None
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "prepared":
                if (
                    database_custody.activation_attempt is not None
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "consuming":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state in ("active", "closing"):
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "closed":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or database_custody.prepared is not None
                    or database_custody.operation is not None
                    or type(database_custody.snapshot)
                    is not MemoryProviderDatabaseOperationSnapshot
                ):
                    raise _pin_unavailable()
            else:
                raise _pin_unavailable()
            operation = database_custody.operation
            snapshot = database_custody.snapshot
            database_custody.state = "releasing"
        terminal_snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        if operation is not None:
            terminal_snapshot = _validate_memory_profile_provider_database_snapshot(
                operation.interrupt_and_revoke()
            )
        elif snapshot is not None:
            terminal_snapshot = _validate_memory_profile_provider_database_snapshot(snapshot)
        with self.__lock:
            current_transaction_attempt = database_custody.transaction_attempt
            if (
                self.__profile_provider_database_custody[ordinal] is not database_custody
                or database_custody.state != "releasing"
                or database_custody.operation is not operation
                or database_custody.snapshot is not snapshot
                or (
                    current_transaction_attempt is not transaction_attempt
                    and current_transaction_attempt is not None
                )
            ):
                raise _pin_unavailable()
            database_custody.prepared = None
            database_custody.activation_attempt = None
            database_custody.operation = None
            if current_transaction_attempt is None:
                database_custody.transaction_attempt = None
                database_custody.snapshot = None
                database_custody.state = "spent"
            else:
                if type(terminal_snapshot) is not MemoryProviderDatabaseOperationSnapshot:
                    raise _pin_unavailable()
                database_custody.snapshot = terminal_snapshot
                database_custody.state = "spent_pending_transaction"

    def _revalidate_prepared_profile_coordination(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        try:
            if _guard is not _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD:
                raise _pin_unavailable()
            self.__revalidate_profile_coordination_snapshot(
                expected_state="prepared",
                prepared_owner=prepared_owner,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revoke(self) -> None:
        with self.__lock:
            lanes = tuple(custody.lane for custody in self.__admission_custody)
            caller_seal = self.__caller_seal
            lane_execution_custodies = self.__lane_execution_custodies
            database_operations: list[
                tuple[
                    _MemoryProfileProviderDatabaseCustody,
                    _MemoryProfileProviderDatabaseOperation,
                    _MemoryProfileProviderDatabaseActivationAttempt,
                ]
            ] = []
            for item in self.__profile_provider_database_custody:
                if type(item) is not _MemoryProfileProviderDatabaseCustody:
                    continue
                operation = item.operation
                winning_claim = item.activation_attempt
                if (
                    item.state in ("active", "closing", "releasing", "revoking")
                    and type(operation) is _MemoryProfileProviderDatabaseOperation
                    and type(winning_claim) is _MemoryProfileProviderDatabaseActivationAttempt
                    and item.snapshot is None
                ):
                    item.state = "revoking"
                    item.prepared = None
                    item.transaction_attempt = None
                    database_operations.append((item, operation, winning_claim))
                elif (
                    item.state in ("closed", "revoked_closed")
                    and type(winning_claim) is _MemoryProfileProviderDatabaseActivationAttempt
                    and item.prepared is None
                    and item.operation is None
                    and type(item.snapshot) is MemoryProviderDatabaseOperationSnapshot
                ):
                    item.state = "revoked_closed"
                    item.transaction_attempt = None
                else:
                    item.state = "revoked"
                    item.activation_attempt = None
                    item.prepared = None
                    item.operation = None
                    item.snapshot = None
                    item.transaction_attempt = None
            self.__state = "revoking" if database_operations else "revoked"
        for database_custody, operation, winning_claim in database_operations:
            validated: MemoryProviderDatabaseOperationSnapshot | None = None
            try:
                validated = _validate_memory_profile_provider_database_snapshot(
                    operation.interrupt_and_revoke()
                )
            except BaseException:
                with suppress(BaseException):
                    validated = _validate_memory_profile_provider_database_snapshot(
                        operation.snapshot
                    )
                _interrupt_profile_provider_database_operation_no_raise(operation)
            with self.__lock:
                if (
                    database_custody.state == "revoking"
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.operation is operation
                    and database_custody.snapshot is None
                    and database_custody.transaction_attempt is None
                ):
                    database_custody.prepared = None
                    database_custody.operation = None
                    if validated is None:
                        database_custody.activation_attempt = None
                        database_custody.snapshot = None
                        database_custody.state = "revoked"
                    else:
                        database_custody.snapshot = validated
                        database_custody.state = "revoked_closed"
        with self.__lock:
            self.__state = "revoked"
        if type(lane_execution_custodies) is tuple:
            for lane_custody in lane_execution_custodies:
                with suppress(BaseException):
                    lane_custody._revoke_from_capsule()
        _revoke_admitted_lanes_no_raise(lanes)
        if type(caller_seal) in (
            _FinalizedMemoryRecallCallerSeal,
            _FinalizedMemoryObserveCallerSeal,
        ):
            with suppress(BaseException):
                caller_seal._revoke()

    def __profile_lane_outer_evidence(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[
        AgentRunMemoryAwareBinding,
        AgentRunMemoryAwareAuthorityScope,
        _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ]:
        with self.__lock:
            if self.__state != "prepared" or self.__prepared_owner is not prepared_owner:
                raise _pin_unavailable()
            binding = self.__binding
            authority_scope = self.__authority_scope
            caller_seal = self.__caller_seal
            participant_seals = self.__participant_seals
        if (
            type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(caller_seal)
            not in (_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal)
            or type(participant_seals) is not tuple
        ):
            raise _pin_unavailable()
        self.__profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        return binding, authority_scope, caller_seal, participant_seals

    def __profile_lane_admission_custody(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _MemoryProfileLaneAdmissionCustody:
        with self.__lock:
            lane_custodies = self.__lane_execution_custodies
            participant_seals = self.__participant_seals
            if (
                self.__state != "prepared"
                or self.__prepared_owner is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or type(ordinal) is not int
                or ordinal < 0
                or ordinal >= len(self.__admission_custody)
                or len(lane_custodies) != len(self.__admission_custody)
                or len(participant_seals) != len(self.__admission_custody)
                or lane_custodies[ordinal] is not lane_custody
                or participant_seals[ordinal] is not participant_seal
                or not lane_custody._is_exact_capsule_link(
                    capsule=self,
                    prepared_owner=prepared_owner,
                    participant_seal=participant_seal,
                    ordinal=ordinal,
                )
            ):
                raise _pin_unavailable()
            custody = self.__admission_custody[ordinal]
            final_plan = self.__final_plan
        if final_plan.participants[ordinal] is not custody.participant:
            raise _pin_unavailable()
        return custody

    def __profile_lane_database_cleanup_custody(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _MemoryProfileLaneAdmissionCustody:
        """Validate immutable cleanup identity after live authority is gone."""

        with self.__lock:
            lane_custodies = self.__lane_execution_custodies
            participant_seals = self.__participant_seals
            if (
                self.__state not in ("prepared", "revoking", "revoked")
                or self.__prepared_owner is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or type(ordinal) is not int
                or ordinal < 0
                or ordinal >= len(self.__admission_custody)
                or len(lane_custodies) != len(self.__admission_custody)
                or len(participant_seals) != len(self.__admission_custody)
                or lane_custodies[ordinal] is not lane_custody
                or participant_seals[ordinal] is not participant_seal
                or not lane_custody._is_exact_capsule_link(
                    capsule=self,
                    prepared_owner=prepared_owner,
                    participant_seal=participant_seal,
                    ordinal=ordinal,
                )
            ):
                raise _pin_unavailable()
            custody = self.__admission_custody[ordinal]
            final_plan = self.__final_plan
        if final_plan.participants[ordinal] is not custody.participant:
            raise _pin_unavailable()
        return custody

    def _revoke_no_raise(self) -> None:
        with suppress(BaseException):
            self._revoke()

    def _revoke_join_candidate_no_raise(
        self,
        caller_seal: object,
    ) -> None:
        self._revoke_no_raise()
        if type(caller_seal) in (
            _FinalizedMemoryRecallCallerSeal,
            _FinalizedMemoryObserveCallerSeal,
        ):
            with suppress(BaseException):
                caller_seal._revoke()

    def __revalidate_profile_coordination_snapshot(
        self,
        *,
        expected_state: str,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner | None,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        with self.__lock:
            if (
                self.__state != expected_state
                or self.__prepared_owner is not prepared_owner
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__caller_seal is not caller_seal
                or self.__participant_seals is not participant_seals
            ):
                raise _pin_unavailable()
            final_plan = self.__final_plan
        self.__validate_finalized_profile_caller(
            final_plan=final_plan,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        self.__validate_runtime_currentness()
        self.__validate_finalized_profile_caller(
            final_plan=final_plan,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        with self.__lock:
            if (
                self.__state != expected_state
                or self.__final_plan is not final_plan
                or self.__prepared_owner is not prepared_owner
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__caller_seal is not caller_seal
                or self.__participant_seals is not participant_seals
            ):
                raise _pin_unavailable()

    def __validate_finalized_profile_caller(
        self,
        *,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        if type(final_plan) is PreparedMemoryRecallPlan:
            caller_type = _FinalizedMemoryRecallCallerSeal
            participant_seal_type = _MemoryRecallParticipantCallerSeal
        elif type(final_plan) is PreparedMemoryObservePlan:
            caller_type = _FinalizedMemoryObserveCallerSeal
            participant_seal_type = _MemoryObserveParticipantCallerSeal
        else:
            raise _pin_unavailable()
        if (
            type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(caller_seal) is not caller_type
            or type(participant_seals) is not tuple
            or any(type(seal) is not participant_seal_type for seal in participant_seals)
            or len(final_plan.participants) != len(participant_seals)
        ):
            raise _pin_unavailable()
        caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=final_plan,
        )
        if caller_seal._ordered_participant_seals() is not participant_seals:
            raise _pin_unavailable()
        self.__validate_static_custody()
        for participant, participant_seal in zip(
            final_plan.participants,
            participant_seals,
            strict=True,
        ):
            participant_seal._revalidate_owner_and_participant_structure(
                caller_seal=caller_seal,
                participant=participant,
            )
        caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=final_plan,
        )

    def __validate_runtime_currentness(self) -> None:
        self.__validate_static_custody()
        for ordinal, custody in enumerate(self.__admission_custody):
            self.__validate_profile_lane_runtime_currentness_after_static(
                custody=custody,
                ordinal=ordinal,
            )

    def __validate_profile_lane_runtime_currentness(
        self,
        *,
        custody: _MemoryProfileLaneAdmissionCustody,
        ordinal: int,
    ) -> None:
        """Revalidate only one claimed lane's dynamic dependency generation."""

        try:
            self.__validate_static_custody()
            self.__validate_profile_lane_runtime_currentness_after_static(
                custody=custody,
                ordinal=ordinal,
            )
        except BaseException:
            try:
                self.__validate_static_custody()
            except BaseException:
                self._revoke_no_raise()
            raise
        try:
            self.__validate_static_custody()
        except BaseException:
            self._revoke_no_raise()
            raise

    def __validate_profile_lane_runtime_currentness_after_static(
        self,
        *,
        custody: _MemoryProfileLaneAdmissionCustody,
        ordinal: int,
    ) -> None:
        if (
            type(custody) is not _MemoryProfileLaneAdmissionCustody
            or type(ordinal) is not int
            or ordinal < 0
            or ordinal >= len(self.__admission_custody)
            or self.__admission_custody[ordinal] is not custody
        ):
            raise _pin_unavailable()
        admission = custody.admission
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=admission,
            custody=custody,
        )
        if len(admission.embedding_currentness) > 1:
            raise _pin_unavailable()
        embedding_seal = (
            admission.embedding_currentness[0] if admission.embedding_currentness else None
        )
        _require_prepared_memory_profile_participant_current(
            home=self.__app_home,
            plugin_source_roots=self.__plugin_source_roots,
            runtime_snapshot=self.__runtime,
            caller_activation=self.__caller_activation,
            provider_currentness=admission.provider_currentness,
            retention_currentness=admission.retention_currentness,
            participant=participant,
            sealed_embedding_binding=None if embedding_seal is None else embedding_seal.binding,
        )
        if embedding_seal is not None:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self.__plugin_source_roots,
                runtime_snapshot=self.__runtime,
                seal=embedding_seal,
            )
        provider_evidence = _memory_provider_runtime_evidence_from_currentness(
            runtime_snapshot=self.__runtime,
            currentness=admission.provider_currentness,
        )
        evidence = _compose_memory_runtime_evidence(
            caller_activation=self.__caller_activation,
            provider_evidence=provider_evidence,
        )
        _require_memory_profile_resolver_current(
            runtime=self.__runtime,
            evidence=evidence,
            admission=admission,
        )

    def __validate_static_custody(self) -> None:
        final_plan = self.__final_plan
        if type(final_plan) is PreparedMemoryRecallPlan:
            participant_type = PreparedMemoryRecallParticipant
            lane_custody_type = _MemoryRecallProfileLaneExecutionCustody
            lane_types = (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
            selection_type = _MemoryRecallPrebindingSelection
        elif type(final_plan) is PreparedMemoryObservePlan:
            participant_type = PreparedMemoryObserveParticipant
            lane_custody_type = _MemoryObserveProfileLaneExecutionCustody
            lane_types = (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            selection_type = _MemoryObservePrebindingSelection
        else:
            raise _pin_unavailable()
        if (
            not isinstance(self.__app_home, Path)
            or resolve_home(self.__app_home) != self.__app_home
            or type(self.__plugin_source_roots) is not tuple
            or any(not isinstance(root, Path) for root in self.__plugin_source_roots)
            or type(self.__mounted_runtime) is not MountedPluginRuntime
            or type(self.__runtime) is not PluginRuntimeLoadingResult
            or self.__mounted_runtime.loading_result is not self.__runtime
            or type(self.__caller_activation) is not ActivatedPluginManifestDigest
            or final_plan.caller_activation is not self.__caller_activation
            or type(self.__admissions) is not tuple
            or type(self.__admission_custody) is not tuple
            or type(self.__profile_provider_database_custody) is not list
            or len(final_plan.participants) != len(self.__admissions)
            or len(self.__admissions) != len(self.__admission_custody)
            or len(self.__admission_custody) != len(self.__profile_provider_database_custody)
            or any(
                item is not None and type(item) is not _MemoryProfileProviderDatabaseCustody
                for item in self.__profile_provider_database_custody
            )
            or (
                self.__state == "prepared"
                and (
                    type(self.__lane_execution_custodies) is not tuple
                    or type(self.__participant_seals) is not tuple
                    or self.__prepared_owner is None
                    or len(self.__lane_execution_custodies) != len(self.__admission_custody)
                    or len(self.__participant_seals) != len(self.__admission_custody)
                )
            )
            or (
                self.__state != "prepared"
                and self.__state != "revoked"
                and self.__lane_execution_custodies is not None
            )
        ):
            raise _pin_unavailable()
        final_plan.__post_init__()
        for ordinal, (participant, admission, custody) in enumerate(
            zip(
                final_plan.participants,
                self.__admissions,
                self.__admission_custody,
                strict=True,
            )
        ):
            sealed_participant = _require_memory_profile_lane_admission_custody_current(
                admission=admission,
                custody=custody,
            )
            if (
                type(participant) is not participant_type
                or type(admission) is not _MemoryProfileLaneAdmission
                or type(admission.selection) is not selection_type
                or type(admission.lane) not in lane_types
                or admission.lane.participant is not participant
                or sealed_participant is not participant
                or participant.caller_activation is not self.__caller_activation
            ):
                raise _pin_unavailable()
            if self.__state == "prepared":
                lane_execution_custodies = self.__lane_execution_custodies
                participant_seals = self.__participant_seals
                if (
                    type(lane_execution_custodies) is not tuple
                    or type(participant_seals) is not tuple
                    or type(lane_execution_custodies[ordinal]) is not lane_custody_type
                    or not lane_execution_custodies[ordinal]._is_exact_capsule_link(
                        capsule=self,
                        prepared_owner=self.__prepared_owner,
                        participant_seal=participant_seals[ordinal],
                        ordinal=ordinal,
                    )
                ):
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
        return "<volatile Memory profile plan-coordination capsule>"


class _VolatileMemoryProfilePlanAdmissionClaim:
    """Exact owner of one profile plan and its coordination capsule."""

    __slots__ = ("__capsule", "__lock", "__owner", "__state")

    def __init__(self, capsule: _VolatileMemoryProfilePlanCoordinationCapsule) -> None:
        if type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule:
            raise _pin_unavailable()
        self.__capsule = capsule
        self.__lock = RLock()
        self.__owner: object | None = None
        self.__state = "unbound"

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "unbound" or self.__owner is not None:
                    self.__state = "revoked"
                    raise _pin_unavailable()
                self.__capsule._bind(
                    admitted_plan=admitted_plan,
                    final_plan=final_plan,
                    lanes=lanes,
                )
                self.__owner = admitted_plan
                self.__state = "ready"
        except BaseException:
            self._revoke()
            raise

    def _take_for_profile_coordination(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        try:
            with self.__lock:
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
                capsule = self.__capsule._take_for_profile_coordination(
                    admitted_plan=admitted_plan,
                    lanes=lanes,
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                    caller_activation=caller_activation,
                    final_plan=final_plan,
                )
                self.__state = "transferred"
                return capsule
        except BaseException:
            self._revoke()
            raise

    def _revalidate_for_profile_authority(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
                self.__capsule._revalidate_for_profile_authority(
                    admitted_plan=admitted_plan,
                    lanes=lanes,
                    final_plan=final_plan,
                )
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
        except BaseException:
            self._revoke()
            raise

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            capsule = self.__capsule
        capsule._revoke()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<volatile Memory profile plan-admission claim>"


class _VolatileMemoryPlanAdmissionClaim:
    """One-shot owner joining one final plan to its exact ordered admitted lanes."""

    __slots__ = ("__lock", "__owner", "__state")

    def __init__(self) -> None:
        self.__lock = RLock()
        self.__owner: tuple[object, object, object] | None = None
        self.__state = "ready"

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: object,
        lanes: object,
    ) -> None:
        with self.__lock:
            owner = self.__owner
            candidate = (admitted_plan, final_plan, lanes)
            if owner is None:
                self.__owner = candidate
                return
            if owner[0] is not admitted_plan or owner[1] is not final_plan or owner[2] is not lanes:
                raise _pin_unavailable() from None

    def _claim_for_fanout(self, admitted_plan: object) -> None:
        with self.__lock:
            owner = self.__owner
            if owner is None or owner[0] is not admitted_plan or self.__state != "ready":
                raise _pin_unavailable() from None
            self.__state = "claimed"

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"

    def __repr__(self) -> str:
        return "<volatile Memory plan-admission claim>"


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryRecallPlan:
    plan: PreparedMemoryRecallPlan
    lanes: tuple[_AdmittedMemoryRecallLane, ...]
    _claim: _VolatileMemoryPlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryPlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryRecallPlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _claim_for_fanout(self) -> None:
        self._claim._claim_for_fanout(self)

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryObservePlan:
    plan: PreparedMemoryObservePlan
    lanes: tuple[_AdmittedMemoryObserveLane, ...]
    _claim: _VolatileMemoryPlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryPlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryObservePlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _claim_for_fanout(self) -> None:
        self._claim._claim_for_fanout(self)

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryRecallProfilePlan:
    plan: PreparedMemoryRecallPlan
    lanes: tuple[_AdmittedMemoryRecallLane, ...]
    _claim: _VolatileMemoryProfilePlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryProfilePlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryRecallPlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _take_for_profile_coordination(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        return self._claim._take_for_profile_coordination(
            admitted_plan=self,
            lanes=self.lanes,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=caller_activation,
            final_plan=final_plan,
        )

    def _revalidate_for_profile_authority(self) -> None:
        self._claim._revalidate_for_profile_authority(
            admitted_plan=self,
            lanes=self.lanes,
            final_plan=self.plan,
        )

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<admitted Memory Recall profile plan>"


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryObserveProfilePlan:
    plan: PreparedMemoryObservePlan
    lanes: tuple[_AdmittedMemoryObserveLane, ...]
    _claim: _VolatileMemoryProfilePlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryProfilePlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryObservePlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _take_for_profile_coordination(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryObservePlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        return self._claim._take_for_profile_coordination(
            admitted_plan=self,
            lanes=self.lanes,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=caller_activation,
            final_plan=final_plan,
        )

    def _revalidate_for_profile_authority(self) -> None:
        self._claim._revalidate_for_profile_authority(
            admitted_plan=self,
            lanes=self.lanes,
            final_plan=self.plan,
        )

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<admitted Memory Observe profile plan>"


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


def _admit_memory_recall_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryRecallPrebindingPlan,
) -> _AdmittedMemoryRecallPlan:
    """Materialize the complete ordered Recall plan before semantic disclosure."""

    admitted: list[_AdmittedMemoryRecallLane] = []
    try:
        if type(prebinding_plan) is not _MemoryRecallPrebindingPlan:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        roots = _source_roots(plugin_source_roots)
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        if not prebinding_plan.selections:
            return _AdmittedMemoryRecallPlan(
                plan=prepare_memory_recall_plan(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=mounted_runtime.loading_result,
                    caller_plugin_id=prebinding_plan.caller_plugin_id,
                    selections=(),
                ),
                lanes=(),
                _claim=_VolatileMemoryPlanAdmissionClaim(),
            )
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            lane = _admit_memory_recall_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=prebinding_plan.caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
            admitted.append(lane)
            _resolve_memory_recall_execution_profile(participant=lane.participant)
        plan = PreparedMemoryRecallPlan(
            caller_activation=admitted[0].participant.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        return _AdmittedMemoryRecallPlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=_VolatileMemoryPlanAdmissionClaim(),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise
    except Exception:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise


def _admit_memory_observe_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryObservePrebindingPlan,
) -> _AdmittedMemoryObservePlan:
    """Materialize the complete ordered Observe plan before semantic disclosure."""

    admitted: list[_AdmittedMemoryObserveLane] = []
    try:
        if type(prebinding_plan) is not _MemoryObservePrebindingPlan:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        roots = _source_roots(plugin_source_roots)
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        if not prebinding_plan.selections:
            return _AdmittedMemoryObservePlan(
                plan=prepare_memory_observe_plan(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=mounted_runtime.loading_result,
                    caller_plugin_id=prebinding_plan.caller_plugin_id,
                    selections=(),
                ),
                lanes=(),
                _claim=_VolatileMemoryPlanAdmissionClaim(),
            )
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            lane = _admit_memory_observe_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=prebinding_plan.caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
            admitted.append(lane)
            profile = _resolve_memory_observe_execution_profile(participant=lane.participant)
            if (
                selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
                and profile.persistence_admitted
            ):
                raise _pin_unavailable()
        plan = PreparedMemoryObservePlan(
            caller_activation=admitted[0].participant.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        return _AdmittedMemoryObservePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=_VolatileMemoryPlanAdmissionClaim(),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise
    except Exception:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise


def _admit_memory_recall_profile_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryRecallPrebindingPlan,
    admission_lease: _MemoryRecallProfilePlanAdmissionLease,
) -> _AdmittedMemoryRecallProfilePlan:
    """Admit one exact Memory-aware Recall plan without generic caller authority."""

    admitted: list[_AdmittedMemoryRecallLane] = []
    lane_admissions: list[_MemoryProfileLaneAdmission] = []
    lease = (
        admission_lease if type(admission_lease) is _MemoryRecallProfilePlanAdmissionLease else None
    )
    try:
        if type(prebinding_plan) is not _MemoryRecallPrebindingPlan or lease is None:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        fence = _open_memory_profile_admission_fence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            admission_lease=lease,
            caller_plugin_id=prebinding_plan.caller_plugin_id,
        )
        lease._revalidate_exact_selections(selections=prebinding_plan.selections)
        fence.revalidate()
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            sealed_selection = lease._claim_selection_once(selection=selection)
            lane_admission = _admit_memory_recall_profile_participant(
                fence=fence,
                selection=sealed_selection,
                operation_nonce=operation_nonce,
            )
            lane = lane_admission.lane
            if type(lane) not in (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            ):
                raise _pin_unavailable()
            admitted.append(lane)
            lane_admissions.append(lane_admission)
            _resolve_memory_recall_execution_profile(participant=lane.participant)
        _seal_memory_profile_admitted_lanes_without_callbacks(
            fence=fence,
            admissions=tuple(lane_admissions),
        )
        plan = PreparedMemoryRecallPlan(
            caller_activation=fence.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        claim = _new_memory_profile_plan_admission_claim(
            fence=fence,
            final_plan=plan,
            admissions=tuple(lane_admissions),
        )
        lease._complete(plan=plan)
        return _AdmittedMemoryRecallProfilePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=claim,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise
    except Exception:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise


def _admit_memory_observe_profile_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryObservePrebindingPlan,
    admission_lease: _MemoryObserveProfilePlanAdmissionLease,
) -> _AdmittedMemoryObserveProfilePlan:
    """Admit one exact Memory-aware Observe plan without generic caller authority."""

    admitted: list[_AdmittedMemoryObserveLane] = []
    lane_admissions: list[_MemoryProfileLaneAdmission] = []
    lease = (
        admission_lease
        if type(admission_lease) is _MemoryObserveProfilePlanAdmissionLease
        else None
    )
    try:
        if type(prebinding_plan) is not _MemoryObservePrebindingPlan or lease is None:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        fence = _open_memory_profile_admission_fence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            admission_lease=lease,
            caller_plugin_id=prebinding_plan.caller_plugin_id,
        )
        lease._revalidate_exact_selections(selections=prebinding_plan.selections)
        fence.revalidate()
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            sealed_selection = lease._claim_selection_once(selection=selection)
            lane_admission = _admit_memory_observe_profile_participant(
                fence=fence,
                selection=sealed_selection,
                operation_nonce=operation_nonce,
            )
            lane = lane_admission.lane
            if type(lane) not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            ):
                raise _pin_unavailable()
            admitted.append(lane)
            lane_admissions.append(lane_admission)
            profile = _resolve_memory_observe_execution_profile(participant=lane.participant)
            if (
                sealed_selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
                and profile.persistence_admitted
            ):
                raise _pin_unavailable()
        _seal_memory_profile_admitted_lanes_without_callbacks(
            fence=fence,
            admissions=tuple(lane_admissions),
        )
        plan = PreparedMemoryObservePlan(
            caller_activation=fence.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        claim = _new_memory_profile_plan_admission_claim(
            fence=fence,
            final_plan=plan,
            admissions=tuple(lane_admissions),
        )
        lease._complete(plan=plan)
        return _AdmittedMemoryObserveProfilePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=claim,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise
    except Exception:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise


def _open_memory_profile_admission_fence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    admission_lease: _MemoryRecallProfilePlanAdmissionLease
    | _MemoryObserveProfilePlanAdmissionLease,
    caller_plugin_id: str,
) -> _MemoryProfileAdmissionFence:
    if type(mounted_runtime) is not MountedPluginRuntime or type(admission_lease) not in (
        _MemoryRecallProfilePlanAdmissionLease,
        _MemoryObserveProfilePlanAdmissionLease,
    ):
        raise _pin_unavailable()
    roots = _source_roots(plugin_source_roots)
    canonical_roots = tuple(root.resolve() for root in roots)
    if (
        not roots
        or len(canonical_roots) != len(set(canonical_roots))
        or any(not root.is_dir() for root in canonical_roots)
    ):
        raise _pin_unavailable()
    app_home = resolve_home(home)
    caller_activation = admission_lease._bind_exact_mounted_runtime(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=roots,
    )
    runtime = mounted_runtime.loading_result
    if (
        caller_activation.plugin_id != caller_plugin_id
        or type(runtime) is not PluginRuntimeLoadingResult
    ):
        raise _pin_unavailable()
    fence = _MemoryProfileAdmissionFence(
        app_home=app_home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        runtime=runtime,
        caller_activation=caller_activation,
        admission_lease=admission_lease,
    )
    fence.revalidate()
    return fence


def _new_memory_profile_plan_admission_claim(
    *,
    fence: _MemoryProfileAdmissionFence,
    final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    admissions: tuple[_MemoryProfileLaneAdmission, ...],
) -> _VolatileMemoryProfilePlanAdmissionClaim:
    if (
        type(fence) is not _MemoryProfileAdmissionFence
        or type(final_plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan)
        or type(admissions) is not tuple
    ):
        raise _pin_unavailable()
    return _VolatileMemoryProfilePlanAdmissionClaim(
        _VolatileMemoryProfilePlanCoordinationCapsule(
            _guard=_MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD,
            app_home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            mounted_runtime=fence.mounted_runtime,
            runtime=fence.runtime,
            caller_activation=fence.caller_activation,
            final_plan=final_plan,
            admissions=admissions,
        )
    )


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
        fence.revalidate()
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
        _current_memory_profile_runtime_evidence(fence, provider_currentness)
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
            fence.revalidate()
            resolver = _exact_memory_profile_pin_resolver_or_none(fence.runtime, evidence)
            resolver_callable = (
                None if resolver is None else object.__getattribute__(resolver, "resolver")
            )
            fence.revalidate()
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
        _current_memory_profile_runtime_evidence(fence, provider_currentness)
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
    fence.revalidate()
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
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        source=source,
        evidence=provider_evidence,
    )
    evidence = _current_memory_profile_runtime_evidence(
        fence,
        provider_currentness,
    )
    retention_currentness = (
        None
        if retention_inference is None
        else _capture_memory_retention_inference_currentness(
            runtime_snapshot=fence.runtime,
            provider_currentness=provider_currentness,
            owner_activation=evidence.provider_activation,
            dependency=retention_inference,
        )
    )
    fence.revalidate()
    return provider_currentness, evidence, retention_currentness


def _current_memory_profile_runtime_evidence(
    fence: _MemoryProfileAdmissionFence,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
) -> _MemoryRuntimeEvidence:
    fence.revalidate()
    provider_evidence = _memory_provider_runtime_evidence_from_currentness(
        runtime_snapshot=fence.runtime,
        currentness=provider_currentness,
    )
    fence.revalidate()
    return _compose_memory_runtime_evidence(
        caller_activation=fence.caller_activation,
        provider_evidence=provider_evidence,
    )


def _seal_memory_profile_admitted_lanes_without_callbacks(
    *,
    fence: _MemoryProfileAdmissionFence,
    admissions: tuple[_MemoryProfileLaneAdmission, ...],
) -> None:
    """Final callback-free all-lane currentness sweep."""

    if type(admissions) is not tuple:
        raise _pin_unavailable()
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
        )
        if embedding_seal is not None:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                seal=embedding_seal,
            )
        current = _current_memory_profile_runtime_evidence(
            fence,
            admission.provider_currentness,
        )
        _require_memory_profile_resolver_current(
            runtime=fence.runtime,
            evidence=current,
            admission=admission,
        )
        fence.revalidate()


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


def _revalidate_memory_profile_callback_host(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> None:
    """Revalidate the complete callback-free host route at a plugin boundary."""

    current = _current_memory_profile_runtime_evidence(fence, provider_currentness)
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
            )
    else:
        raise _pin_unavailable()
    fence.revalidate()


def _admit_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant:
    """Certify one Recall lane without receiving or exposing semantic input."""

    try:
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence = _resolve_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
        )
        if _exact_pin_resolver_or_none(runtime, evidence) is not None:
            return _materialize_memory_recall_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
        return _certify_unpinned_memory_recall_participant(
            home=home,
            roots=roots,
            runtime=runtime,
            evidence=evidence,
            selection=selection,
            operation_nonce=operation_nonce,
        )
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None


def _admit_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant:
    """Certify one semantic or policy-denied Observe lane without input."""

    try:
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence = _resolve_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
        )
        persistence_denied = selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
        resolver = None if persistence_denied else _exact_pin_resolver_or_none(runtime, evidence)
        if resolver is not None:
            return _materialize_memory_observe_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
        return _certify_unpinned_memory_observe_participant(
            home=home,
            roots=roots,
            runtime=runtime,
            evidence=evidence,
            selection=selection,
            operation_nonce=operation_nonce,
            require_resolver_absent=not persistence_denied,
        )
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None


def _materialize_memory_recall_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> tuple[
    _MaterializedMemoryRecallParticipant,
    tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...],
]:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(evidence) is not _MemoryRuntimeEvidence:
            raise _pin_unavailable()
        resolved = _resolve_memory_profile_active_generation_pin(
            fence=fence,
            selection=selection,
            operation_nonce=operation_nonce,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        evidence = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
        )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        query_embedding = None
        embedding_currentness: tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...] = ()
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            fence.revalidate()

            def revalidate_embedding_host() -> None:
                _revalidate_memory_profile_callback_host(
                    fence=fence,
                    selection=selection,
                    provider_currentness=provider_currentness,
                    retention_currentness=retention_currentness,
                    evidence=evidence,
                    selected_resolver=selected_resolver,
                    selected_resolver_callable=selected_resolver_callable,
                )

            embedding_binding, embedding_seal = _resolve_active_embedding_binding_profile(
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                resolved=resolved,
                host_revalidate=revalidate_embedding_host,
            )
            query_embedding = MemoryQueryEmbeddingDependency(embedding_binding)
            embedding_currentness = (embedding_seal,)
            _require_memory_profile_selected_resolver_current(
                runtime=fence.runtime,
                evidence=evidence,
                selected_resolver=selected_resolver,
                selected_resolver_callable=selected_resolver_callable,
            )
            fence.revalidate()
        dependency = MemoryDependencyProfile.for_recall(
            selection.dependency_id,
            evidence.provider_activation,
            query_embedding=query_embedding,
        )
        participant = _prepare_memory_recall_profile_participant(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=MemoryRecallParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
            sealed_embedding_binding=(
                None if not embedding_currentness else embedding_currentness[0].binding
            ),
        )
        fence.revalidate()
        for embedding_seal in embedding_currentness:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                seal=embedding_seal,
            )
        return (
            _MaterializedMemoryRecallParticipant(
                participant=participant,
                operation_nonce=_validate_operation_nonce(operation_nonce),
                pin_state=resolved.state,
                _active_pin=resolved._active_pin,
            ),
            embedding_currentness,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _materialize_memory_observe_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> tuple[
    _MaterializedMemoryObserveParticipant,
    tuple[_ProfileScopedModelEmbeddingBindingCurrentness, ...],
]:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(evidence) is not _MemoryRuntimeEvidence:
            raise _pin_unavailable()
        resolved = _resolve_memory_profile_active_generation_pin(
            fence=fence,
            selection=selection,
            operation_nonce=operation_nonce,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        evidence = _current_memory_profile_runtime_evidence(
            fence,
            provider_currentness,
        )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        fence.revalidate()

        def revalidate_embedding_host() -> None:
            _revalidate_memory_profile_callback_host(
                fence=fence,
                selection=selection,
                provider_currentness=provider_currentness,
                retention_currentness=retention_currentness,
                evidence=evidence,
                selected_resolver=selected_resolver,
                selected_resolver_callable=selected_resolver_callable,
            )

        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            embedding_binding, embedding_seal = _resolve_active_embedding_binding_profile(
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                resolved=resolved,
                host_revalidate=revalidate_embedding_host,
            )
            desired_embedding_settings_revision = None
        else:
            (
                embedding_binding,
                desired_embedding_settings_revision,
                embedding_seal,
            ) = _resolve_desired_embedding_binding_profile(
                home=fence.app_home,
                plugin_source_roots=fence.plugin_source_roots,
                runtime_snapshot=fence.runtime,
                evidence=evidence,
                host_revalidate=revalidate_embedding_host,
            )
        _require_memory_profile_selected_resolver_current(
            runtime=fence.runtime,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        fence.revalidate()
        dependency = MemoryDependencyProfile.for_observe(
            selection.dependency_id,
            evidence.provider_activation,
            retention_inference=selection.retention_inference,
            document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
            desired_embedding_settings_revision=desired_embedding_settings_revision,
        )
        participant = _prepare_memory_observe_profile_participant(
            home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            caller_activation=fence.caller_activation,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            selection=MemoryObserveParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
            sealed_embedding_binding=embedding_seal.binding,
        )
        fence.revalidate()
        _revalidate_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=fence.plugin_source_roots,
            runtime_snapshot=fence.runtime,
            seal=embedding_seal,
        )
        return (
            _MaterializedMemoryObserveParticipant(
                participant=participant,
                operation_nonce=_validate_operation_nonce(operation_nonce),
                pin_state=resolved.state,
                _active_pin=resolved._active_pin,
            ),
            (embedding_seal,),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _certify_unpinned_memory_recall_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
) -> _CertifiedUnpinnedMemoryRecallParticipant:
    dependency = MemoryDependencyProfile.for_recall(
        selection.dependency_id,
        evidence.provider_activation,
        query_embedding=None,
    )
    participant = _prepare_memory_recall_profile_participant(
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        caller_activation=fence.caller_activation,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        selection=MemoryRecallParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
        sealed_embedding_binding=None,
    )
    current = _current_memory_profile_runtime_evidence(
        fence,
        provider_currentness,
    )
    if _exact_memory_profile_pin_resolver_or_none(fence.runtime, current) is not None:
        raise _pin_unavailable()
    _require_prepared_memory_profile_participant_current(
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        caller_activation=fence.caller_activation,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        participant=participant,
        sealed_embedding_binding=None,
    )
    return _CertifiedUnpinnedMemoryRecallParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _certify_unpinned_memory_observe_profile_participant(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    require_resolver_absent: bool,
) -> _CertifiedUnpinnedMemoryObserveParticipant:
    if type(require_resolver_absent) is not bool:
        raise _pin_unavailable()
    dependency = MemoryDependencyProfile.for_observe(
        selection.dependency_id,
        evidence.provider_activation,
        retention_inference=selection.retention_inference,
        document_embedding=None,
    )
    participant = _prepare_memory_observe_profile_participant(
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        caller_activation=fence.caller_activation,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        selection=MemoryObserveParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
        sealed_embedding_binding=None,
    )
    current = _current_memory_profile_runtime_evidence(
        fence,
        provider_currentness,
    )
    if (
        require_resolver_absent
        and _exact_memory_profile_pin_resolver_or_none(fence.runtime, current) is not None
    ):
        raise _pin_unavailable()
    _require_prepared_memory_profile_participant_current(
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        runtime_snapshot=fence.runtime,
        caller_activation=fence.caller_activation,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        participant=participant,
        sealed_embedding_binding=None,
    )
    return _CertifiedUnpinnedMemoryObserveParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _resolve_memory_profile_active_generation_pin(
    *,
    fence: _MemoryProfileAdmissionFence,
    selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    operation_nonce: str,
    provider_currentness: _MemoryProviderRuntimeCurrentness,
    retention_currentness: _MemoryRetentionInferenceCurrentness | None,
    evidence: _MemoryRuntimeEvidence,
    selected_resolver: MemoryActiveGenerationPinResolverReference,
    selected_resolver_callable: Callable[[Any, Any], Any],
) -> _ResolvedMemoryActiveGenerationPin:
    if (
        type(selected_resolver) is not MemoryActiveGenerationPinResolverReference
        or object.__getattribute__(selected_resolver, "resolver") is not selected_resolver_callable
    ):
        raise _pin_unavailable()
    _revalidate_memory_profile_callback_host(
        fence=fence,
        selection=selection,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        evidence=evidence,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
    )
    query = _MemoryActiveGenerationPinQuery(
        memory_scope_id=selection.memory_scope.memory_scope_id,
        operation_nonce=operation_nonce,
    )

    def resolve_with_database(provider_database: Any) -> Any:
        context = _MemoryActiveGenerationPinResolverContext(provider_database)
        try:
            return selected_resolver_callable(query, context)
        finally:
            context._revoke()

    (
        memory_scope_digest,
        recipient_digest,
        downstream_flow_digest,
        policy_digest,
        limits_digest,
    ) = _preflight_profile_digests(selection)
    prepared_database = _prepare_memory_profile_active_generation_pin_database(
        home=fence.app_home,
        plugin_source_roots=fence.plugin_source_roots,
        mounted_runtime=fence.mounted_runtime,
        caller_plugin_id=fence.caller_activation.plugin_id,
        caller_activated_manifest_digest=fence.caller_activation.manifest_digest,
        provider_currentness=provider_currentness,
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
        _revalidate_memory_profile_callback_host(
            fence=fence,
            selection=selection,
            provider_currentness=provider_currentness,
            retention_currentness=retention_currentness,
            evidence=evidence,
            selected_resolver=selected_resolver,
            selected_resolver_callable=selected_resolver_callable,
        )
        _require_preflight_inputs_current(
            selection=selection,
            query=query,
            evidence=evidence,
            binding=prepared_database.binding,
        )

    raw_result = _read_prepared_memory_profile_active_generation_pin_database(
        prepared=prepared_database,
        revalidate=revalidate,
        work=resolve_with_database,
    )
    _revalidate_memory_profile_callback_host(
        fence=fence,
        selection=selection,
        provider_currentness=provider_currentness,
        retention_currentness=retention_currentness,
        evidence=evidence,
        selected_resolver=selected_resolver,
        selected_resolver_callable=selected_resolver_callable,
    )
    _require_preflight_inputs_current(
        selection=selection,
        query=query,
        evidence=evidence,
        binding=prepared_database.binding,
    )
    fence.revalidate()
    return _validate_pin_result(raw_result)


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


def _materialize_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryRecallParticipant:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence, resolved = _resolve_active_generation_pin(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            operation_nonce=operation_nonce,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
        )
        query_embedding = None
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            query_embedding = MemoryQueryEmbeddingDependency(
                _resolve_active_embedding_binding(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=runtime,
                    evidence=evidence,
                    resolved=resolved,
                )
            )
        dependency = MemoryDependencyProfile.for_recall(
            selection.dependency_id,
            evidence.provider_activation,
            query_embedding=query_embedding,
        )
        participant = prepare_memory_recall_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            selection=MemoryRecallParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
        )
        _require_final_participant_matches_evidence(participant, evidence)
        return _MaterializedMemoryRecallParticipant(
            participant=participant,
            operation_nonce=_validate_operation_nonce(operation_nonce),
            pin_state=resolved.state,
            _active_pin=resolved._active_pin,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _materialize_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryObserveParticipant:
    resolved: _ResolvedMemoryActiveGenerationPin | None = None
    try:
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence, resolved = _resolve_active_generation_pin(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            operation_nonce=operation_nonce,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
        )
        if resolved.state is _MemoryActiveGenerationPinState.ACTIVE:
            embedding_binding = _resolve_active_embedding_binding(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                evidence=evidence,
                resolved=resolved,
            )
            desired_embedding_settings_revision = None
        else:
            (
                embedding_binding,
                desired_embedding_settings_revision,
            ) = _resolve_desired_embedding_binding(
                home=home,
                plugin_source_roots=roots,
                runtime_snapshot=runtime,
                evidence=evidence,
            )
        dependency = MemoryDependencyProfile.for_observe(
            selection.dependency_id,
            evidence.provider_activation,
            retention_inference=selection.retention_inference,
            document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
            desired_embedding_settings_revision=(desired_embedding_settings_revision),
        )
        participant = prepare_memory_observe_participant(
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime,
            caller_plugin_id=caller_plugin_id,
            selection=MemoryObserveParticipantSelection(
                provider_id=selection.provider_id,
                participant_ordinal=selection.participant_ordinal,
                participant_required=selection.participant_required,
                memory_scope=selection.memory_scope,
                recipient=selection.recipient,
                downstream_flow=selection.downstream_flow,
                policy=selection.policy,
                limits=selection.limits,
                dependency=dependency,
            ),
        )
        _require_final_participant_matches_evidence(participant, evidence)
        return _MaterializedMemoryObserveParticipant(
            participant=participant,
            operation_nonce=_validate_operation_nonce(operation_nonce),
            pin_state=resolved.state,
            _active_pin=resolved._active_pin,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_resolved_pin_no_raise(resolved)
        raise
    except Exception:
        _revoke_resolved_pin_no_raise(resolved)
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_resolved_pin_no_raise(resolved)
        raise


def _certify_unpinned_memory_recall_participant(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _CertifiedUnpinnedMemoryRecallParticipant:
    dependency = MemoryDependencyProfile.for_recall(
        selection.dependency_id,
        evidence.provider_activation,
        query_embedding=None,
    )
    participant = prepare_memory_recall_participant(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        selection=MemoryRecallParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
    )
    _require_final_participant_matches_evidence(participant, evidence)
    current = _revalidate_memory_prebinding_runtime_evidence(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        evidence=evidence,
    )
    if _exact_pin_resolver_or_none(runtime, current) is not None:
        raise _pin_unavailable()
    _require_final_participant_matches_evidence(participant, current)
    return _CertifiedUnpinnedMemoryRecallParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


def _certify_unpinned_memory_observe_participant(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
    require_resolver_absent: bool,
) -> _CertifiedUnpinnedMemoryObserveParticipant:
    if type(require_resolver_absent) is not bool:
        raise _pin_unavailable()
    dependency = MemoryDependencyProfile.for_observe(
        selection.dependency_id,
        evidence.provider_activation,
        retention_inference=selection.retention_inference,
        document_embedding=None,
    )
    participant = prepare_memory_observe_participant(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        caller_plugin_id=evidence.caller_activation.plugin_id,
        selection=MemoryObserveParticipantSelection(
            provider_id=selection.provider_id,
            participant_ordinal=selection.participant_ordinal,
            participant_required=selection.participant_required,
            memory_scope=selection.memory_scope,
            recipient=selection.recipient,
            downstream_flow=selection.downstream_flow,
            policy=selection.policy,
            limits=selection.limits,
            dependency=dependency,
        ),
    )
    _require_final_participant_matches_evidence(participant, evidence)
    current = _revalidate_memory_prebinding_runtime_evidence(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=runtime,
        evidence=evidence,
    )
    if require_resolver_absent and _exact_pin_resolver_or_none(runtime, current) is not None:
        raise _pin_unavailable()
    _require_final_participant_matches_evidence(participant, current)
    return _CertifiedUnpinnedMemoryObserveParticipant(
        participant=participant,
        operation_nonce=_validate_operation_nonce(operation_nonce),
    )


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
    if (
        type(binding) is not ModelEmbeddingOperationBindingContext
        or binding.vector_space_digest != resolved.vector_space_digest
    ):
        raise _pin_unavailable()
    return binding


def _resolve_active_embedding_binding_profile(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
    resolved: _ResolvedMemoryActiveGenerationPin,
    host_revalidate: Callable[[], None],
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
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=resolved.embedding_provider_id,
        model_id=resolved.embedding_model_id,
        host_revalidate=host_revalidate,
    )
    if (
        type(binding) is not ModelEmbeddingOperationBindingContext
        or binding.vector_space_digest != resolved.vector_space_digest
    ):
        raise _pin_unavailable()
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
        evidence=evidence,
    )
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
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
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    str,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    provider_id, model_id, settings_revision = _resolve_desired_embedding_selection(
        home=home,
        plugin_source_roots=plugin_source_roots,
        evidence=evidence,
    )
    binding, seal = _resolve_profile_scoped_model_embedding_operation_binding(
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
    evidence: _MemoryRuntimeEvidence,
) -> tuple[str, str, str]:
    artifact = resolve_activated_plugin_settings_schema(
        home=home,
        plugin_source_roots=plugin_source_roots,
        plugin_id=evidence.provider_activation.plugin_id,
    )
    if type(artifact) is not PluginSettingsSchemaArtifact:
        raise _pin_unavailable()
    inspection = get_plugin_settings(
        home=home,
        plugin_id=evidence.provider_activation.plugin_id,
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
