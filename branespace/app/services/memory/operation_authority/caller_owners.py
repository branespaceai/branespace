from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, NoReturn

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON,
    _ProfileScopedCallerEvidence,
    _raise_admission_failure,
    _require_evidence_outer,
    _revalidate_caller_evidence,
    _revalidate_plan_caller_activation,
    _revalidate_stored_caller_evidence,
    _revoke_construction_pair_for_evidence,
    _selection_snapshots,
    _unavailable,
    _validate_admission_plan,
)
from branespace.app.services.memory.operation_authority.caller_runtime_bridge import (
    _caller_activation_for_exact_mounted_runtime,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _FINAL_SEAL_GUARD as _FINAL_SEAL_GUARD,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _PARTICIPANT_SEAL_GUARD as _PARTICIPANT_SEAL_GUARD,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _FinalizedMemoryObserveCallerSeal as _FinalizedMemoryObserveCallerSeal,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _FinalizedMemoryRecallCallerSeal as _FinalizedMemoryRecallCallerSeal,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _FinalizedProfileCallerSeal as _FinalizedProfileCallerSeal,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _MemoryObserveParticipantCallerSeal as _MemoryObserveParticipantCallerSeal,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _MemoryRecallParticipantCallerSeal as _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_authority.caller_seals import (
    _ProfileScopedParticipantSeal as _ProfileScopedParticipantSeal,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

if TYPE_CHECKING:
    from branespace.app.services.extensions.runtime import (
        ActivatedPluginManifestDigest,
        MountedPluginRuntime,
    )
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )

__all__: tuple[str, ...] = ()

_CONSTRUCTION_GUARD = object()
_PLAN_ADMISSION_LEASE_GUARD = object()


class _ProfileCallerConstructionClaim:
    __slots__ = (
        "__admission_lease",
        "__admitted_plan",
        "__evidence",
        "__final_seal",
        "__lock",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        evidence: _ProfileScopedCallerEvidence,
    ) -> None:
        if _guard is not _CONSTRUCTION_GUARD or type(evidence) is not _ProfileScopedCallerEvidence:
            raise _unavailable()
        self.__evidence = evidence
        self.__admission_lease: _ProfilePlanAdmissionLease | None = None
        self.__admitted_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan | None = None
        self.__final_seal: _FinalizedProfileCallerSeal | None = None
        self.__lock = RLock()
        self.__state = "ready"

    def _revalidate_construction_evidence(
        self,
        *,
        outer_prebinding: object,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "ready":
                    raise _unavailable()
                evidence = self.__evidence
            _revalidate_caller_evidence(
                evidence=evidence,
                outer_prebinding=outer_prebinding,
                selections=selections,
            )
            with self.__lock:
                if self.__state != "ready" or self.__evidence is not evidence:
                    raise _unavailable()
        except BaseException:
            self._revoke()
            raise

    def _begin_plan_admission_for_lane(
        self,
        *,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        runtime_observation=None,
    ) -> _MemoryRecallProfilePlanAdmissionLease | _MemoryObserveProfilePlanAdmissionLease:
        with self.__lock:
            invalid = self.__state != "ready" or selections is not self.__evidence.selections
            evidence = self.__evidence
            if not invalid:
                self.__state = "admitting"
        if invalid:
            self._revoke()
            raise _unavailable()
        lease: _ProfilePlanAdmissionLease | None = None
        try:
            _revalidate_caller_evidence(
                evidence=evidence,
                outer_prebinding=evidence.outer_prebinding,
                selections=selections,
                runtime_observation=runtime_observation,
            )
            if type(self) is _MemoryRecallProfileCallerConstructionClaim:
                if evidence.capability_name != MEMORY_RECALL_CAPABILITY_NAME:
                    raise _unavailable()
                lease = _MemoryRecallProfilePlanAdmissionLease(
                    _guard=_PLAN_ADMISSION_LEASE_GUARD,
                    owner=self,
                    evidence=evidence,
                )
            elif type(self) is _MemoryObserveProfileCallerConstructionClaim:
                if evidence.capability_name != MEMORY_OBSERVE_CAPABILITY_NAME:
                    raise _unavailable()
                lease = _MemoryObserveProfilePlanAdmissionLease(
                    _guard=_PLAN_ADMISSION_LEASE_GUARD,
                    owner=self,
                    evidence=evidence,
                )
            else:
                raise _unavailable()
            with self.__lock:
                if (
                    self.__state != "admitting"
                    or self.__evidence is not evidence
                    or self.__admission_lease is not None
                ):
                    raise _unavailable()
                self.__admission_lease = lease
            lease._revalidate_owner_link()
            return lease
        except BaseException:
            if isinstance(lease, _ProfilePlanAdmissionLease):
                lease._revoke_from_owner()
            self._revoke()
            raise

    def _revalidate_admission_lease(
        self,
        *,
        lease: _ProfilePlanAdmissionLease,
        evidence: _ProfileScopedCallerEvidence,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "admitting"
                or self.__admission_lease is not lease
                or self.__evidence is not evidence
            ):
                raise _unavailable()

    def _complete_plan_admission(
        self,
        *,
        lease: _ProfilePlanAdmissionLease,
        evidence: _ProfileScopedCallerEvidence,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "admitting"
                or self.__admission_lease is not lease
                or self.__evidence is not evidence
                or self.__admitted_plan is not None
            ):
                self.__state = "revoked"
                raise _unavailable()
            self.__admitted_plan = plan
            self.__state = "admitted"

    def _revalidate_admitted_plan(
        self,
        *,
        lease: _ProfilePlanAdmissionLease,
        evidence: _ProfileScopedCallerEvidence,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "admitted"
                or self.__admission_lease is not lease
                or self.__evidence is not evidence
                or self.__admitted_plan is not plan
            ):
                raise _unavailable()

    def _take_for_finalization(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> _ProfileScopedCallerEvidence:
        try:
            with self.__lock:
                if self.__state != "admitted" or self.__admitted_plan is not plan:
                    raise _unavailable()
                evidence = self.__evidence
                lease = self.__admission_lease
                self.__state = "finalizing"
            if not isinstance(lease, _ProfilePlanAdmissionLease):
                raise _unavailable()
            lease._revalidate_completed_admission(
                owner=self,
                evidence=evidence,
                plan=plan,
                runtime_observation=runtime_observation,
            )
            _revalidate_stored_caller_evidence(evidence, runtime_observation=runtime_observation)
        except BaseException:
            self._revoke()
            raise
        return evidence

    def _outer_prebinding_for_joint_finalization(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> object:
        try:
            with self.__lock:
                if self.__state != "admitted" or self.__admitted_plan is not plan:
                    raise _unavailable()
                evidence = self.__evidence
                lease = self.__admission_lease
            if not isinstance(lease, _ProfilePlanAdmissionLease):
                raise _unavailable()
            lease._revalidate_completed_admission(
                owner=self,
                evidence=evidence,
                plan=plan,
                runtime_observation=runtime_observation,
            )
            _revalidate_stored_caller_evidence(evidence, runtime_observation=runtime_observation)
            with self.__lock:
                if (
                    self.__state != "admitted"
                    or self.__evidence is not evidence
                    or self.__admission_lease is not lease
                    or self.__admitted_plan is not plan
                ):
                    raise _unavailable()
                return evidence.outer_prebinding
        except BaseException:
            self._revoke()
            raise

    def _complete_finalization(
        self,
        evidence: _ProfileScopedCallerEvidence,
        seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "finalizing"
                or self.__evidence is not evidence
                or not isinstance(seal, _FinalizedProfileCallerSeal)
            ):
                self.__state = "revoked"
                raise _unavailable()
            self.__final_seal = seal
            self.__state = "finalized"

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            evidence = self.__evidence
            admission_lease = self.__admission_lease
            seal = self.__final_seal
        if isinstance(admission_lease, _ProfilePlanAdmissionLease):
            admission_lease._revoke_from_owner()
        if isinstance(seal, _FinalizedProfileCallerSeal):
            seal._revoke()
        _revoke_construction_pair_for_evidence(evidence)

    def __copy__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile-scoped caller construction claim>"


class _MemoryRecallProfileCallerConstructionClaim(_ProfileCallerConstructionClaim):
    __slots__ = ()

    def _begin_plan_admission(
        self,
        *,
        selections: tuple[_MemoryRecallPrebindingSelection, ...],
        runtime_observation=None,
    ) -> _MemoryRecallProfilePlanAdmissionLease:
        lease = self._begin_plan_admission_for_lane(
            selections=selections, runtime_observation=runtime_observation
        )
        if type(lease) is not _MemoryRecallProfilePlanAdmissionLease:
            self._revoke()
            raise _unavailable()
        return lease


class _MemoryObserveProfileCallerConstructionClaim(_ProfileCallerConstructionClaim):
    __slots__ = ()

    def _begin_plan_admission(
        self,
        *,
        selections: tuple[_MemoryObservePrebindingSelection, ...],
        runtime_observation=None,
    ) -> _MemoryObserveProfilePlanAdmissionLease:
        lease = self._begin_plan_admission_for_lane(
            selections=selections, runtime_observation=runtime_observation
        )
        if type(lease) is not _MemoryObserveProfilePlanAdmissionLease:
            self._revoke()
            raise _unavailable()
        return lease


class _ProfilePlanAdmissionLease:
    __slots__ = (
        "__caller_activation",
        "__evidence",
        "__lock",
        "__next_ordinal",
        "__owner",
        "__plan",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        owner: _ProfileCallerConstructionClaim,
        evidence: _ProfileScopedCallerEvidence,
    ) -> None:
        if (
            _guard is not _PLAN_ADMISSION_LEASE_GUARD
            or type(evidence) is not _ProfileScopedCallerEvidence
            or type(owner)
            not in (
                _MemoryRecallProfileCallerConstructionClaim,
                _MemoryObserveProfileCallerConstructionClaim,
            )
        ):
            raise _unavailable()
        self.__owner = owner
        self.__evidence = evidence
        self.__caller_activation: ActivatedPluginManifestDigest | None = None
        self.__next_ordinal = 0
        self.__plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan | None = None
        self.__state = "live"
        self.__lock = RLock()

    def _bind_caller_activation(self, *, caller_activation: ActivatedPluginManifestDigest) -> None:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is not None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            _revalidate_plan_caller_activation(
                evidence=evidence,
                caller_activation=caller_activation,
            )
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not None
                ):
                    raise _unavailable()
                self.__caller_activation = caller_activation
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _response_construction_pair_custody(self) -> object:
        """Return the exact sequential pair only for selected-v2 source retention."""

        with self.__lock:
            evidence = self.__evidence
            owner = self.__owner
            pair = evidence.construction_pair_custody
            if self.__state != "live" or evidence.profile != "sequential" or pair is None:
                raise _unavailable()
        owner._revalidate_admission_lease(lease=self, evidence=evidence)
        return pair

    def _runtime_publications(self):
        """Expose only exact loaded metadata for one callback-free observation."""
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            evidence, owner = self.__evidence, self.__owner
        owner._revalidate_admission_lease(lease=self, evidence=evidence)
        outer = _require_evidence_outer(evidence)
        return outer._runtime_publications() if evidence.profile == "sequential" else (None,)

    def _bind_exact_mounted_runtime(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        app_home: Path,
        source_roots: tuple[Path, ...],
        runtime_observation=None,
    ) -> ActivatedPluginManifestDigest:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is not None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            caller_activation = _caller_activation_for_exact_mounted_runtime(
                evidence=evidence,
                mounted_runtime=mounted_runtime,
                app_home=app_home,
                source_roots=source_roots,
                runtime_observation=runtime_observation,
            )
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not None
                ):
                    raise _unavailable()
                self.__caller_activation = caller_activation
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            return caller_activation
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _revalidate_bound_caller_activation(
        self,
        *,
        caller_activation: ActivatedPluginManifestDigest,
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is not caller_activation:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            _revalidate_plan_caller_activation(
                evidence=evidence,
                caller_activation=caller_activation,
            )
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not caller_activation
                ):
                    raise _unavailable()
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _revalidate_exact_mounted_runtime(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        app_home: Path,
        source_roots: tuple[Path, ...],
        runtime_observation=None,
    ) -> ActivatedPluginManifestDigest:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
                caller_activation = self.__caller_activation
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            current_activation = _caller_activation_for_exact_mounted_runtime(
                evidence=evidence,
                mounted_runtime=mounted_runtime,
                app_home=app_home,
                source_roots=source_roots,
                runtime_observation=runtime_observation,
            )
            if current_activation is not caller_activation:
                raise _unavailable()
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not caller_activation
                ):
                    raise _unavailable()
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            return caller_activation
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _revalidate_exact_selections(
        self,
        *,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        runtime_observation=None,
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
                caller_activation = self.__caller_activation
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            _revalidate_caller_evidence(
                evidence=evidence,
                outer_prebinding=evidence.outer_prebinding,
                selections=selections,
                runtime_observation=runtime_observation,
            )
            _revalidate_plan_caller_activation(
                evidence=evidence,
                caller_activation=caller_activation,
                runtime_observation=runtime_observation,
            )
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not caller_activation
                ):
                    raise _unavailable()
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _claim_selection_once(
        self,
        *,
        selection: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
        runtime_observation=None,
    ) -> _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
                caller_activation = self.__caller_activation
                ordinal = self.__next_ordinal
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            _revalidate_plan_caller_activation(
                evidence=evidence,
                caller_activation=caller_activation,
                runtime_observation=runtime_observation,
            )
            current_snapshots = _selection_snapshots(
                selections=evidence.selections,
                capability_name=evidence.capability_name,
            )
            if (
                current_snapshots != evidence.selection_snapshots
                or ordinal >= len(evidence.selections)
                or selection is not evidence.selections[ordinal]
                or selection.participant_ordinal != ordinal
            ):
                raise _unavailable()
            baseline_selection = evidence.selection_snapshots[ordinal]
            from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
                _snapshot_prebinding_selection,
            )

            sealed_selection = _snapshot_prebinding_selection(baseline_selection)
            if sealed_selection is baseline_selection or type(sealed_selection) is not type(
                baseline_selection
            ):
                raise _unavailable()
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not caller_activation
                    or self.__next_ordinal != ordinal
                ):
                    raise _unavailable()
                self.__next_ordinal = ordinal + 1
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            return sealed_selection
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _complete(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
                caller_activation = self.__caller_activation
                next_ordinal = self.__next_ordinal
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            if next_ordinal != len(evidence.selections):
                raise _unavailable()
            _validate_admission_plan(
                evidence=evidence,
                caller_activation=caller_activation,
                plan=plan,
                runtime_observation=runtime_observation,
            )
            with self.__lock:
                if (
                    self.__state != "live"
                    or self.__owner is not owner
                    or self.__evidence is not evidence
                    or self.__caller_activation is not caller_activation
                    or self.__next_ordinal != next_ordinal
                    or self.__plan is not None
                ):
                    raise _unavailable()
            owner._complete_plan_admission(
                lease=self,
                evidence=evidence,
                plan=plan,
            )
            with self.__lock:
                if self.__state != "live" or self.__plan is not None:
                    raise _unavailable()
                self.__plan = plan
                self.__state = "completed"
            owner._revalidate_admitted_plan(
                lease=self,
                evidence=evidence,
                plan=plan,
            )
        except BaseException as error:
            self._revoke()
            _raise_admission_failure(error)

    def _revalidate_completed_admission(
        self,
        *,
        owner: _ProfileCallerConstructionClaim,
        evidence: _ProfileScopedCallerEvidence,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        runtime_observation=None,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "completed"
                or self.__owner is not owner
                or self.__evidence is not evidence
                or self.__plan is not plan
            ):
                raise _unavailable()
            caller_activation = self.__caller_activation
            next_ordinal = self.__next_ordinal
        if caller_activation is None or next_ordinal != len(evidence.selections):
            raise _unavailable()
        _validate_admission_plan(
            evidence=evidence,
            caller_activation=caller_activation,
            plan=plan,
            runtime_observation=runtime_observation,
        )
        with self.__lock:
            if (
                self.__state != "completed"
                or self.__owner is not owner
                or self.__evidence is not evidence
                or self.__caller_activation is not caller_activation
                or self.__next_ordinal != next_ordinal
                or self.__plan is not plan
            ):
                raise _unavailable()

    def _revalidate_owner_link(self) -> None:
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            owner = self.__owner
            evidence = self.__evidence
        owner._revalidate_admission_lease(lease=self, evidence=evidence)
        with self.__lock:
            if (
                self.__state != "live"
                or self.__owner is not owner
                or self.__evidence is not evidence
            ):
                raise _unavailable()

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            owner = self.__owner
        owner._revoke()

    def _revoke_from_owner(self) -> None:
        with self.__lock:
            self.__state = "revoked"

    def __copy__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile plan-admission lease>"


class _MemoryRecallProfilePlanAdmissionLease(_ProfilePlanAdmissionLease):
    __slots__ = ()

    def _claim_selection_once(
        self,
        *,
        selection: _MemoryRecallPrebindingSelection,
        runtime_observation=None,
    ) -> _MemoryRecallPrebindingSelection:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _MemoryRecallPrebindingSelection,
        )

        sealed_selection = super()._claim_selection_once(
            selection=selection, runtime_observation=runtime_observation
        )
        if type(sealed_selection) is not _MemoryRecallPrebindingSelection:
            self._revoke()
            raise _unavailable()
        return sealed_selection

    def _complete(self, *, plan: PreparedMemoryRecallPlan, runtime_observation=None) -> None:
        super()._complete(plan=plan, runtime_observation=runtime_observation)


class _MemoryObserveProfilePlanAdmissionLease(_ProfilePlanAdmissionLease):
    __slots__ = ()

    def _claim_selection_once(
        self,
        *,
        selection: _MemoryObservePrebindingSelection,
        runtime_observation=None,
    ) -> _MemoryObservePrebindingSelection:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _MemoryObservePrebindingSelection,
        )

        sealed_selection = super()._claim_selection_once(
            selection=selection, runtime_observation=runtime_observation
        )
        if type(sealed_selection) is not _MemoryObservePrebindingSelection:
            self._revoke()
            raise _unavailable()
        return sealed_selection

    def _complete(self, *, plan: PreparedMemoryObservePlan, runtime_observation=None) -> None:
        super()._complete(plan=plan, runtime_observation=runtime_observation)
