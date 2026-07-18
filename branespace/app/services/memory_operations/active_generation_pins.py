from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from branespace.app.services.memory_operations.active_generation_pin_values import (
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
from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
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
    _MemoryRuntimeEvidence,
    _resolve_memory_prebinding_runtime_evidence,
    _revalidate_memory_prebinding_runtime_evidence,
    _source_evidence,
    _source_roots,
    prepare_memory_observe_participant,
    prepare_memory_observe_plan,
    prepare_memory_recall_participant,
    prepare_memory_recall_plan,
)
from branespace.app.services.memory_provider_databases.pin_reads import (
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory_provider_databases.queries import (
    _prepare_memory_active_generation_pin_database,
    _prepare_memory_revectorization_active_generation_pin_database,
    _PreparedMemoryActiveGenerationPinDatabase,
    _revalidate_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.model_embedding.bindings import (
    ModelEmbeddingOperationBindingContext,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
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
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationProviderContextPinReadPurpose,
    MemoryRevectorizationStartPinReadPurpose,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)

_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"

_AdmittedMemoryRecallLane = (
    _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant
)
_AdmittedMemoryObserveLane = (
    _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant
)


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


def _resolve_desired_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    evidence: _MemoryRuntimeEvidence,
) -> tuple[ModelEmbeddingOperationBindingContext, str]:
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
    binding = resolve_model_embedding_operation_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=evidence.provider_activation.plugin_id,
        provider_id=selector.provider_id,
        model_id=selector.model_id,
    )
    if type(binding) is not ModelEmbeddingOperationBindingContext:
        raise _pin_unavailable()
    return binding, snapshot.revision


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
