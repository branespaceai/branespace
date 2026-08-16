from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _memory_provider_runtime_evidence_from_currentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    _require_prepared_memory_profile_participant_current,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _compose_memory_runtime_evidence,
)
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.models.embedding.bindings import (
    _revalidate_profile_scoped_model_embedding_operation_binding,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

from .admission import (
    _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
    _MemoryProfileLaneAdmission,
    _MemoryProfileLaneAdmissionCustody,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseCustody,
    _require_memory_profile_lane_admission_custody_current,
)
from .binding_resolution import (
    _interrupt_profile_provider_database_operation_no_raise,
    _require_memory_profile_resolver_current,
    _revoke_admitted_lanes_no_raise,
    _validate_memory_profile_provider_database_snapshot,
)
from .profile_selected_cleanup import _MemoryProfileSelectedCleanupMixin


class _MemoryProfileValidationMixin(_MemoryProfileSelectedCleanupMixin):
    __slots__ = ()

    def _revoke(self) -> None:
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            lanes = tuple(
                custody.lane
                for custody in self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
            )
            caller_seal = self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
            lane_execution_custodies = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
            )
            database_operations: list[
                tuple[
                    _MemoryProfileProviderDatabaseCustody,
                    _MemoryProfileProviderDatabaseOperation,
                    _MemoryProfileProviderDatabaseActivationAttempt,
                ]
            ] = []
            for item in self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody:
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
            self._VolatileMemoryProfilePlanCoordinationCapsule__state = (
                "revoking" if database_operations else "revoked"
            )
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
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    database_custody.state == "revoking"
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.operation is operation
                    and database_custody.snapshot is None
                    and database_custody.transaction_attempt is None
                ):
                    if validated is None:
                        # Legacy revoke remains no-raise, but it must not erase
                        # unresolved process-local custody needed by the
                        # selected-v2 proof-bearing retry path.
                        database_custody.prepared = None
                        database_custody.operation = operation
                        database_custody.snapshot = None
                        database_custody.state = "cleanup_pending"
                    else:
                        database_custody.prepared = None
                        database_custody.operation = None
                        database_custody.snapshot = validated
                        database_custody.state = "revoked_closed"
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            self._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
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

    def _legacy_execution_identity_for_caller(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _MemoryProfileCallerExecutionIdentity:
        """Adapt exact legacy evidence to the identity already retained by its seal."""

        if (
            type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(final_plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan)
            or type(caller_seal)
            not in (_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal)
        ):
            raise _pin_unavailable()
        execution_identity = caller_seal._execution_identity_for_coordination(
            plan=final_plan,
        )
        if type(execution_identity) is not _MemoryProfileCallerExecutionIdentity:
            raise _pin_unavailable()
        execution_identity._require_exact_legacy(
            binding=binding,
            authority_scope=authority_scope,
        )
        return execution_identity

    def _profile_lane_outer_evidence(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[
        _MemoryProfileCallerExecutionIdentity,
        _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ]:
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
            ):
                raise _pin_unavailable()
            execution_identity = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
            )
            caller_seal = self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
            participant_seals = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
            )
        if (
            type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(caller_seal)
            not in (_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal)
            or type(participant_seals) is not tuple
        ):
            raise _pin_unavailable()
        self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        return execution_identity, caller_seal, participant_seals

    def _profile_lane_admission_custody(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _MemoryProfileLaneAdmissionCustody:
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            lane_custodies = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
            )
            participant_seals = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
            )
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or type(ordinal) is not int
                or ordinal < 0
                or ordinal
                >= len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                or len(lane_custodies)
                != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                or len(participant_seals)
                != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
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
            custody = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody[ordinal]
            final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
        if final_plan.participants[ordinal] is not custody.participant:
            raise _pin_unavailable()
        return custody

    def _profile_lane_database_cleanup_custody(
        self,
        *,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _MemoryProfileLaneAdmissionCustody:
        """Validate immutable cleanup identity after live authority is gone."""

        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            lane_custodies = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
            )
            participant_seals = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
            )
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state
                not in ("prepared", "revoking", "revoked")
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or type(ordinal) is not int
                or ordinal < 0
                or ordinal
                >= len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                or len(lane_custodies)
                != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                or len(participant_seals)
                != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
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
            custody = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody[ordinal]
            final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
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

    def _revalidate_profile_coordination_snapshot(
        self,
        *,
        expected_state: str,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner | None,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != expected_state
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
                is not caller_seal
                or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                is not participant_seals
            ):
                raise _pin_unavailable()
            final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        self._validate_runtime_currentness()
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != expected_state
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
                is not caller_seal
                or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                is not participant_seals
            ):
                raise _pin_unavailable()

    def _revalidate_retired_profile_coordination_currentness(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Legacy ADR-121 adapter for retired retained-plan currentness."""

        if (
            _guard is not _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD
            or prepared_owner is None
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(final_plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan)
        ):
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            execution_identity = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
            )
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "revoked"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
            ):
                raise _pin_unavailable()
        execution_identity._require_exact_legacy(
            binding=binding,
            authority_scope=authority_scope,
        )
        self._revalidate_retired_profile_coordination_currentness_execution_identity(
            _guard=_guard,
            prepared_owner=prepared_owner,
            execution_identity=execution_identity,
            final_plan=final_plan,
        )

    def _revalidate_retired_profile_coordination_currentness_execution_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Revalidate retained plan currentness after normal owner cleanup."""

        if (
            _guard is not _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD
            or prepared_owner is None
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(final_plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan)
        ):
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "revoked"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
            ):
                raise _pin_unavailable()
        execution_identity._revalidate_plan_structure(final_plan)
        self._validate_runtime_currentness()
        execution_identity._revalidate_plan_structure(final_plan)
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "revoked"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
            ):
                raise _pin_unavailable()

    def _validate_finalized_profile_caller(
        self,
        *,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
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
            type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(caller_seal) is not caller_type
            or type(participant_seals) is not tuple
            or any(type(seal) is not participant_seal_type for seal in participant_seals)
            or len(final_plan.participants) != len(participant_seals)
        ):
            raise _pin_unavailable()
        if (
            caller_seal._execution_identity_for_coordination(plan=final_plan)
            is not execution_identity
        ):
            raise _pin_unavailable()
        caller_seal._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=final_plan,
        )
        if caller_seal._ordered_participant_seals() is not participant_seals:
            raise _pin_unavailable()
        self._validate_static_custody()
        for participant, participant_seal in zip(
            final_plan.participants,
            participant_seals,
            strict=True,
        ):
            participant_seal._revalidate_owner_and_participant_structure(
                caller_seal=caller_seal,
                participant=participant,
            )
        caller_seal._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=final_plan,
        )
        if (
            caller_seal._execution_identity_for_coordination(plan=final_plan)
            is not execution_identity
        ):
            raise _pin_unavailable()

    def _validate_runtime_currentness(self) -> None:
        self._validate_static_custody()
        for ordinal, custody in enumerate(
            self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
        ):
            self._validate_profile_lane_runtime_currentness_after_static(
                custody=custody,
                ordinal=ordinal,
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
            self._validate_profile_lane_runtime_currentness_after_static(
                custody=custody,
                ordinal=ordinal,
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
            home=self._VolatileMemoryProfilePlanCoordinationCapsule__app_home,
            plugin_source_roots=self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots,
            runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            caller_activation=self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation,
            provider_currentness=admission.provider_currentness,
            retention_currentness=admission.retention_currentness,
            participant=participant,
            sealed_embedding_binding=None if embedding_seal is None else embedding_seal.binding,
        )
        if embedding_seal is not None:
            _revalidate_profile_scoped_model_embedding_operation_binding(
                plugin_source_roots=self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots,
                runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
                seal=embedding_seal,
            )
        provider_evidence = _memory_provider_runtime_evidence_from_currentness(
            runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            currentness=admission.provider_currentness,
        )
        evidence = _compose_memory_runtime_evidence(
            caller_activation=self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation,
            provider_evidence=provider_evidence,
        )
        _require_memory_profile_resolver_current(
            runtime=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            evidence=evidence,
            admission=admission,
        )

    def _validate_static_custody(self) -> None:
        final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
        if type(final_plan) is PreparedMemoryRecallPlan:
            participant_type = PreparedMemoryRecallParticipant
            lane_custody_type = self._memory_recall_profile_lane_execution_custody_type()
            lane_types = (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            )
            selection_type = _MemoryRecallPrebindingSelection
        elif type(final_plan) is PreparedMemoryObservePlan:
            participant_type = PreparedMemoryObserveParticipant
            lane_custody_type = self._memory_observe_profile_lane_execution_custody_type()
            lane_types = (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            selection_type = _MemoryObservePrebindingSelection
        else:
            raise _pin_unavailable()
        if (
            not isinstance(self._VolatileMemoryProfilePlanCoordinationCapsule__app_home, Path)
            or resolve_home(self._VolatileMemoryProfilePlanCoordinationCapsule__app_home)
            != self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots)
            is not tuple
            or any(
                not isinstance(root, Path)
                for root in self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime)
            is not MountedPluginRuntime
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__runtime)
            is not PluginRuntimeLoadingResult
            or self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime.loading_result
            is not self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation)
            is not ActivatedPluginManifestDigest
            or final_plan.caller_activation
            is not self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation
            or (
                self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity is not None
                and type(self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity)
                is not _MemoryProfileCallerExecutionIdentity
            )
            or (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state
                in ("unbound", "ready", "transferred")
                and self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not None
            )
            or (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state in ("joined", "prepared")
                and type(self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity)
                is not _MemoryProfileCallerExecutionIdentity
            )
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__admissions) is not tuple
            or type(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
            is not tuple
            or type(
                self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody
            )
            is not list
            or len(final_plan.participants)
            != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admissions)
            or len(self._VolatileMemoryProfilePlanCoordinationCapsule__admissions)
            != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
            or len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
            != len(
                self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody
            )
            or any(
                item is not None and type(item) is not _MemoryProfileProviderDatabaseCustody
                for item in self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody
            )
            or (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state == "prepared"
                and (
                    type(
                        self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                    )
                    is not tuple
                    or type(self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals)
                    is not tuple
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner is None
                    or len(
                        self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                    )
                    != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                    or len(self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals)
                    != len(self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody)
                )
            )
            or (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                and self._VolatileMemoryProfilePlanCoordinationCapsule__state != "revoked"
                and self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                is not None
            )
        ):
            raise _pin_unavailable()
        final_plan.__post_init__()
        for ordinal, (participant, admission, custody) in enumerate(
            zip(
                final_plan.participants,
                self._VolatileMemoryProfilePlanCoordinationCapsule__admissions,
                self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody,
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
                or participant.caller_activation
                is not self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation
            ):
                raise _pin_unavailable()
            if self._VolatileMemoryProfilePlanCoordinationCapsule__state == "prepared":
                lane_execution_custodies = (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                )
                participant_seals = (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                )
                if (
                    type(lane_execution_custodies) is not tuple
                    or type(participant_seals) is not tuple
                    or type(lane_execution_custodies[ordinal]) is not lane_custody_type
                    or not lane_execution_custodies[ordinal]._is_exact_capsule_link(
                        capsule=self,
                        prepared_owner=self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner,
                        participant_seal=participant_seals[ordinal],
                        ordinal=ordinal,
                    )
                ):
                    raise _pin_unavailable()


__all__: tuple[str, ...] = ()
