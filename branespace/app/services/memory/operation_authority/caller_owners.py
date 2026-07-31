from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, NoReturn

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON,
    _ProfileScopedCallerEvidence,
    _raise_admission_failure,
    _revalidate_caller_evidence,
    _revalidate_stored_caller_evidence,
    _selection_snapshots,
    _unavailable,
    _validate_admission_plan,
    _validate_final_plan,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware_authority import AgentRunMemoryAwareAuthorityScope
from branespace.kernel.domain.agents.memory_aware_bindings import AgentRunMemoryAwareBinding
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

if TYPE_CHECKING:
    from branespace.app.services.agent_runs.memory_aware.bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )
    from branespace.app.services.plugin_runtime import (
        ActivatedPluginManifestDigest,
        MountedPluginRuntime,
    )

__all__: tuple[str, ...] = ()

_CONSTRUCTION_GUARD = object()
_PLAN_ADMISSION_LEASE_GUARD = object()
_FINAL_SEAL_GUARD = object()
_PARTICIPANT_SEAL_GUARD = object()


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
        outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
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
            )
            _revalidate_stored_caller_evidence(evidence)
        except BaseException:
            self._revoke()
            raise
        return evidence

    def _outer_prebinding_for_joint_finalization(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _AgentRunMemoryAwareOuterPrebinding:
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
            )
            _revalidate_stored_caller_evidence(evidence)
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
            admission_lease = self.__admission_lease
            seal = self.__final_seal
        if isinstance(admission_lease, _ProfilePlanAdmissionLease):
            admission_lease._revoke_from_owner()
        if isinstance(seal, _FinalizedProfileCallerSeal):
            seal._revoke()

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
    ) -> _MemoryRecallProfilePlanAdmissionLease:
        lease = self._begin_plan_admission_for_lane(selections=selections)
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
    ) -> _MemoryObserveProfilePlanAdmissionLease:
        lease = self._begin_plan_admission_for_lane(selections=selections)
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
            evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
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

    def _bind_exact_mounted_runtime(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        app_home: Path,
        source_roots: tuple[Path, ...],
    ) -> ActivatedPluginManifestDigest:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is not None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            caller_activation = (
                evidence.outer_prebinding._caller_activation_for_exact_mounted_runtime(
                    mounted_runtime=mounted_runtime,
                    app_home=app_home,
                    source_roots=source_roots,
                )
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
            evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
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
    ) -> ActivatedPluginManifestDigest:
        try:
            with self.__lock:
                if self.__state != "live" or self.__caller_activation is None:
                    raise _unavailable()
                owner = self.__owner
                evidence = self.__evidence
                caller_activation = self.__caller_activation
            owner._revalidate_admission_lease(lease=self, evidence=evidence)
            current_activation = (
                evidence.outer_prebinding._caller_activation_for_exact_mounted_runtime(
                    mounted_runtime=mounted_runtime,
                    app_home=app_home,
                    source_roots=source_roots,
                )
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
            )
            evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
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
            evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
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
    ) -> _MemoryRecallPrebindingSelection:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _MemoryRecallPrebindingSelection,
        )

        sealed_selection = super()._claim_selection_once(selection=selection)
        if type(sealed_selection) is not _MemoryRecallPrebindingSelection:
            self._revoke()
            raise _unavailable()
        return sealed_selection

    def _complete(self, *, plan: PreparedMemoryRecallPlan) -> None:
        super()._complete(plan=plan)


class _MemoryObserveProfilePlanAdmissionLease(_ProfilePlanAdmissionLease):
    __slots__ = ()

    def _claim_selection_once(
        self,
        *,
        selection: _MemoryObservePrebindingSelection,
    ) -> _MemoryObservePrebindingSelection:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _MemoryObservePrebindingSelection,
        )

        sealed_selection = super()._claim_selection_once(selection=selection)
        if type(sealed_selection) is not _MemoryObservePrebindingSelection:
            self._revoke()
            raise _unavailable()
        return sealed_selection

    def _complete(self, *, plan: PreparedMemoryObservePlan) -> None:
        super()._complete(plan=plan)


class _FinalizedProfileCallerSeal:
    __slots__ = (
        "__authority_scope",
        "__binding",
        "__evidence",
        "__lock",
        "__participant_seals",
        "__plan",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        evidence: _ProfileScopedCallerEvidence,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        if _guard is not _FINAL_SEAL_GUARD or type(evidence) is not _ProfileScopedCallerEvidence:
            raise _unavailable()
        self.__evidence = evidence
        self.__binding = binding
        self.__authority_scope = authority_scope
        self.__plan = plan
        self.__lock = RLock()
        self.__state = "live"
        participant_seal_type = (
            _MemoryRecallParticipantCallerSeal
            if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME
            else _MemoryObserveParticipantCallerSeal
        )
        self.__participant_seals = tuple(
            participant_seal_type(
                _guard=_PARTICIPANT_SEAL_GUARD,
                owner=self,
                participant=participant,
                ordinal=ordinal,
            )
            for ordinal, participant in enumerate(plan.participants)
        )

    def _revalidate_caller_and_seal_structure(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Recheck the agent caller and seal shape, not Memory-provider currentness."""
        with self.__lock:
            if (
                self.__state != "live"
                or binding is not self.__binding
                or authority_scope is not self.__authority_scope
                or plan is not self.__plan
            ):
                raise _unavailable()
            evidence = self.__evidence
        _revalidate_stored_caller_evidence(evidence)
        _validate_final_plan(
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        with self.__lock:
            if (
                self.__state != "live"
                or self.__evidence is not evidence
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__plan is not plan
            ):
                raise _unavailable()

    def _ordered_participant_seals(
        self,
    ) -> (
        tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...]
    ):
        with self.__lock:
            binding = self.__binding
            authority_scope = self.__authority_scope
            plan = self.__plan
        self._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()
            return self.__participant_seals

    def _revalidate_participant(
        self,
        *,
        participant_seal: _ProfileScopedParticipantSeal,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    ) -> None:
        with self.__lock:
            binding = self.__binding
            authority_scope = self.__authority_scope
            plan = self.__plan
            participant_seals = self.__participant_seals
        self._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        try:
            ordinal = next(
                index
                for index, candidate in enumerate(participant_seals)
                if candidate is participant_seal
            )
        except StopIteration:
            raise _unavailable() from None
        if plan.participants[ordinal] is not participant or not participant_seal._is_live_for_owner(
            owner=self,
            participant=participant,
            ordinal=ordinal,
        ):
            raise _unavailable()
        with self.__lock:
            if self.__state != "live":
                raise _unavailable()

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            participant_seals = self.__participant_seals
        for participant_seal in participant_seals:
            participant_seal._revoke()

    def __copy__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<finalized Memory profile-scoped caller seal>"


class _FinalizedMemoryRecallCallerSeal(_FinalizedProfileCallerSeal):
    __slots__ = ()


class _FinalizedMemoryObserveCallerSeal(_FinalizedProfileCallerSeal):
    __slots__ = ()


class _ProfileScopedParticipantSeal:
    __slots__ = ("__lock", "__ordinal", "__owner", "__participant", "__state")

    def __init__(
        self,
        *,
        _guard: object,
        owner: _FinalizedProfileCallerSeal,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        ordinal: int,
    ) -> None:
        if (
            _guard is not _PARTICIPANT_SEAL_GUARD
            or not isinstance(owner, _FinalizedProfileCallerSeal)
            or type(ordinal) is not int
            or ordinal < 0
        ):
            raise _unavailable()
        self.__owner = owner
        self.__participant = participant
        self.__ordinal = ordinal
        self.__state = "live"
        self.__lock = RLock()

    def _revalidate_owner_and_participant_structure(
        self,
        *,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    ) -> None:
        """Recheck exact ownership and structure, not Memory-provider currentness."""
        with self.__lock:
            if (
                self.__state != "live"
                or caller_seal is not self.__owner
                or participant is not self.__participant
            ):
                raise _unavailable()
            owner = self.__owner
        owner._revalidate_participant(
            participant_seal=self,
            participant=participant,
        )
        with self.__lock:
            if self.__state != "live" or self.__owner is not owner:
                raise _unavailable()

    def _is_live_for_owner(
        self,
        *,
        owner: _FinalizedProfileCallerSeal,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        ordinal: int,
    ) -> bool:
        with self.__lock:
            return (
                self.__state == "live"
                and self.__owner is owner
                and self.__participant is participant
                and self.__ordinal == ordinal
            )

    def _revoke(self) -> None:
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
        return "<Memory profile-scoped participant caller seal>"


class _MemoryRecallParticipantCallerSeal(_ProfileScopedParticipantSeal):
    __slots__ = ()


class _MemoryObserveParticipantCallerSeal(_ProfileScopedParticipantSeal):
    __slots__ = ()
