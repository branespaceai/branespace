from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _require_current_memory_observe_authority,
    _require_current_memory_recall_authority,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
    _PreparedMemoryPlanSnapshot,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinState,
    _pin_unavailable,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _MemoryProviderRuntimeCurrentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
    _open_memory_profile_provider_database,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_profile_provider_database,
    _PreparedMemoryProfileProviderDatabase,
    _revalidate_prepared_memory_profile_provider_database,
)
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    acquire_memory_active_generation_exclusive_scope_fence,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileLaneAdmissionCustody,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseCustody,
    _MemoryProfileProviderDatabaseTransactionAttempt,
    _PreparedMemoryProfileProviderDatabaseAdmission,
    _require_memory_profile_lane_admission_custody_current,
)
from .binding_resolution import (
    _interrupt_profile_provider_database_operation_no_raise,
    _validate_memory_profile_provider_database_snapshot,
)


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


def _require_memory_profile_database_lane_eligible(
    *,
    custody: _MemoryProfileLaneAdmissionCustody,
    lane_custody: object,
    admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
    recall_lane_custody_type: type[object],
    observe_lane_custody_type: type[object],
    plan_snapshot: _PreparedMemoryPlanSnapshot | None = None,
) -> PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant:
    """Check the original lane's custody, then return its authoritative metadata."""
    if (
        type(custody) is not _MemoryProfileLaneAdmissionCustody
        or admitted_lane is not custody.lane
        or admitted_lane.operation_nonce != custody.operation_nonce
    ):
        raise _pin_unavailable()
    participant = _require_memory_profile_lane_admission_custody_current(
        admission=custody.admission,
        custody=custody,
        plan_snapshot=plan_snapshot,
    )
    if plan_snapshot is not None:
        participant = plan_snapshot._participant(participant)._materialize()
    if type(lane_custody) is recall_lane_custody_type:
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
    elif type(lane_custody) is observe_lane_custody_type:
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


class _MemoryProfileDatabaseAdmissionMixin:
    __slots__ = ()

    def _prepare_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            plan_snapshot=self._profile_plan_metadata_snapshot(),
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
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not None
            ):
                raise _pin_unavailable()
            self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ] = database_custody
            app_home = self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
            plugin_source_roots = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            mounted_runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
            runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
        self._validate_profile_lane_runtime_currentness(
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
        self._validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        current_custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody or mounted_runtime.loading_result is not runtime:
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not database_custody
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
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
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
            app_home = self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
            plugin_source_roots = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            mounted_runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
        self._validate_profile_lane_runtime_currentness(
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
        current_custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self._validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not database_custody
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
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt,
        corpus_binding,
    ) -> None:
        if (
            _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or type(activation_attempt) is not _MemoryProfileProviderDatabaseActivationAttempt
        ):
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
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
            app_home = self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
            plugin_source_roots = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            mounted_runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
        operation: _MemoryProfileProviderDatabaseOperation | None = None
        try:
            self._require_current_profile_database_authority_for_claimed_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._validate_profile_lane_runtime_currentness(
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
            corpus_binding.require_participant(participant)
            operation = _open_memory_profile_provider_database(
                prepared, corpus_binding=corpus_binding
            )
            operation.__enter__()
            current_custody = self._profile_lane_admission_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._validate_profile_lane_runtime_currentness(
                custody=custody,
                ordinal=ordinal,
            )
            if current_custody is not custody:
                raise _pin_unavailable()
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                        ordinal
                    ]
                    is not database_custody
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
        lane_custody: object,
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
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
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
            app_home = self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
            plugin_source_roots = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            mounted_runtime = self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
        self._validate_profile_lane_runtime_currentness(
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
        current_custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self._validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not database_custody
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
        lane_custody: object,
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
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            custody = self._profile_lane_admission_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            _require_memory_profile_database_lane_eligible(
                custody=custody,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
                recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
                observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
                plan_snapshot=self._profile_plan_metadata_snapshot(),
            )
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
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
        lane_custody: object,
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
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_database_lane_eligible(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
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
            prepared = database_custody.prepared
            app_home = self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
        generation_fence = None
        try:
            if type(participant) is PreparedMemoryObserveParticipant:
                generation_fence = acquire_memory_active_generation_exclusive_scope_fence(
                    app_home=app_home,
                    provider_plugin_id=prepared.binding.provider_plugin_id,
                    memory_scope_id=participant.selection.memory_scope.memory_scope_id,
                )
            # Fence acquisition can wait behind a preflight owner.  Recheck
            # every mutable authority only after that wait and before the
            # provider-private transaction begins.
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
        finally:
            if generation_fence is not None:
                with suppress(BaseException):
                    generation_fence.release()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not database_custody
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

    def _require_current_profile_database_authority_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        plan_snapshot = self._profile_plan_metadata_snapshot()
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
            plan_snapshot=plan_snapshot,
        )
        if plan_snapshot is not None:
            participant = plan_snapshot._participant(participant)._materialize()
        self._validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )
        if type(participant) is PreparedMemoryRecallParticipant:
            _require_current_memory_recall_authority(
                app_home=self._VolatileMemoryProfilePlanCoordinationCapsule__app_home,
                participant=participant,
                runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            )
        elif type(participant) is PreparedMemoryObserveParticipant:
            _require_current_memory_observe_authority(
                app_home=self._VolatileMemoryProfilePlanCoordinationCapsule__app_home,
                participant=participant,
                runtime_snapshot=self._VolatileMemoryProfilePlanCoordinationCapsule__runtime,
            )
        else:
            raise _pin_unavailable()
        current_custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        self._validate_profile_lane_runtime_currentness(
            custody=custody,
            ordinal=ordinal,
        )


__all__: tuple[str, ...] = ()
