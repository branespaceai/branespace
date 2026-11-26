"""Current runtime and dependency checks for a Memory coordination capsule."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _pin_unavailable,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _discover_memory_provider_sources,
    _profile_memory_runtime_evidence,
    _revalidate_profile_dependencies,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _runtime_publications,
)
from branespace.app.services.models.embedding.bindings import (
    _revalidate_profile_scoped_model_embedding_operation_binding,
)

from .admission import (
    _MemoryProfileLaneAdmissionCustody,
    _require_memory_profile_lane_admission_custody_current,
)
from .binding_resolution import (
    _require_memory_profile_resolver_current,
)


class _MemoryProfileCurrentnessMixin:
    __slots__ = ()

    @contextmanager
    def _runtime_read(self, *, storage_session=None):
        """Read runtime and desired settings together at this exact boundary."""
        runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
        publication = runtime._publication_metadata
        if storage_session is None and publication is not None:
            with (
                publication.storage_provider.phase_session(
                    readonly=True,
                    expected_history=publication.history,
                ) as owner,
                owner.admitted_read() as (session, history),
            ):
                if history != publication.history:
                    raise _pin_unavailable()
                with self._runtime_read(storage_session=session) as pair:
                    yield pair
            return
        with observe_runtime_publications(
            self._runtime_publications(), storage_session=storage_session
        ) as observed:
            yield storage_session, observed

    def _runtime_publications(self):
        self._validate_static_custody()
        return _runtime_publications(
            self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
        )

    def _validate_runtime_currentness(
        self,
        *,
        runtime_observation=None,
        storage_session=None,
        settings_observation=None,
    ) -> None:
        self._validate_static_custody()
        custodies = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
        boundary = (
            self._runtime_read(storage_session=storage_session)
            if runtime_observation is None
            else nullcontext((storage_session, runtime_observation))
        )
        with boundary as (storage_session, observed):
            for ordinal, custody in enumerate(custodies):
                self._validate_profile_lane_runtime_currentness_after_static(
                    custody=custody,
                    ordinal=ordinal,
                    runtime_observation=observed,
                    storage_session=storage_session,
                    settings_observation=settings_observation,
                )

    def _validate_profile_lane_runtime_currentness(
        self,
        *,
        custody: _MemoryProfileLaneAdmissionCustody,
        ordinal: int,
    ) -> None:
        """Revalidate only one claimed lane's dynamic dependency generation."""

        try:
            self._validate_static_custody()
            owned = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
            if (
                type(ordinal) is not int
                or not 0 <= ordinal < len(owned)
                or owned[ordinal] is not custody
            ):
                raise _pin_unavailable()
            with observe_runtime_publications(_runtime_publications((custody,))) as observed:
                self._validate_profile_lane_runtime_currentness_after_static(
                    custody=custody,
                    ordinal=ordinal,
                    runtime_observation=observed,
                )
        except BaseException:
            try:
                self._validate_static_custody()
            except BaseException:
                self._revoke_no_raise()
            raise
        try:
            self._validate_static_custody()
        except BaseException:
            self._revoke_no_raise()
            raise

    def _validate_profile_lane_runtime_currentness_after_static(
        self,
        *,
        custody: _MemoryProfileLaneAdmissionCustody,
        ordinal: int,
        runtime_observation,
        storage_session=None,
        settings_observation=None,
    ) -> None:
        if (
            type(custody) is not _MemoryProfileLaneAdmissionCustody
            or type(ordinal) is not int
            or ordinal < 0
            or ordinal >= len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
            or self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody[ordinal]
            is not custody
        ):
            raise _pin_unavailable()
        admission = custody.admission
        plan_snapshot = self._profile_plan_metadata_snapshot()
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=admission,
            custody=custody,
            plan_snapshot=plan_snapshot,
        )
        participant_snapshot = (
            None if plan_snapshot is None else plan_snapshot._participant(participant)
        )
        metadata = (
            participant if participant_snapshot is None else participant_snapshot._materialize()
        )
        if len(admission.embedding_currentness) > 1:
            raise _pin_unavailable()
        embedding_seal = (
            admission.embedding_currentness[0] if admission.embedding_currentness else None
        )
        discovery = _discover_memory_provider_sources(admission.provider_currentness)
        evidence = _profile_memory_runtime_evidence(
            runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            caller_activation=self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation,
            provider_currentness=admission.provider_currentness,
            _source_discovery=discovery,
            runtime_observation=runtime_observation,
            storage_session=storage_session if runtime_observation is None else None,
        )
        # Published metadata is separate from custody tokens. Dependency and
        # handler currentness still belong to this live operation boundary.
        _revalidate_profile_dependencies(
            home=self._VolatileMemoryProfilePlanCoordinationCapsule__app_home,
            plugin_source_roots=self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots,
            runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            provider_currentness=admission.provider_currentness,
            retention_currentness=admission.retention_currentness,
            owner_activation=evidence.provider_activation,
            dependency=metadata.selection.dependency,
            dependency_token=None
            if participant_snapshot is None
            else participant_snapshot.dependency_token,
            sealed_embedding_binding=None if embedding_seal is None else embedding_seal.binding,
            _source_discovery=discovery,
            runtime_observation=runtime_observation,
            storage_session=storage_session,
            settings_observation=settings_observation,
        )
        if (
            (
                participant.caller_activation
                if plan_snapshot is None
                else plan_snapshot.caller_activation_token
            )
            is not evidence.caller_activation
            or metadata.provider != evidence.provider
            or metadata.provider_activation != evidence.provider_activation
            or metadata.provider_contract != evidence.provider_contract
            or any(
                getattr(metadata.provider_load_result, name)
                != getattr(evidence.provider_load_result, name)
                for name in (
                    "plugin_id",
                    "state",
                    "detail",
                    "provider_ids",
                    "provider_handler_ids",
                    "provider_contract_sidecars",
                )
            )
            or object.__getattribute__(metadata.handler, "handler")
            is not admission.provider_currentness._handler_callable
        ):
            raise _pin_unavailable()
        if embedding_seal is not None:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots,
                runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
                seal=embedding_seal,
                runtime_observation=runtime_observation,
                storage_session=storage_session if runtime_observation is None else None,
            )
        _require_memory_profile_resolver_current(
            runtime=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            evidence=evidence,
            admission=admission,
        )
