from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, NoReturn

from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)

if TYPE_CHECKING:
    from branespace.app.services.agent_runs.memory_aware_bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )
    from branespace.app.services.memory_operations.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
    )
    from branespace.app.services.memory_operations.plans import (
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )
    from branespace.app.services.plugin_runtime import (
        ActivatedPluginManifestDigest,
        MountedPluginRuntime,
    )

__all__: tuple[str, ...] = ()

_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON = "Memory profile-scoped caller unavailable."
_CONSTRUCTION_GUARD = object()
_PLAN_ADMISSION_LEASE_GUARD = object()
_FINAL_SEAL_GUARD = object()
_PARTICIPANT_SEAL_GUARD = object()


class _MemoryProfileScopedCallerUnavailable(RuntimeError):
    """Fixed host-only failure for invalid profile-scoped caller evidence."""


class _ProfileScopedCallerEvidence:
    __slots__ = (
        "capability_name",
        "outer_prebinding",
        "role",
        "selection_snapshots",
        "selections",
    )

    def __init__(
        self,
        *,
        outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
        selections: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        selection_snapshots: tuple[_MemoryRecallPrebindingSelection, ...]
        | tuple[_MemoryObservePrebindingSelection, ...],
        role: str,
        capability_name: str,
    ) -> None:
        self.outer_prebinding = outer_prebinding
        self.selections = selections
        self.selection_snapshots = selection_snapshots
        self.role = role
        self.capability_name = capability_name

    def __repr__(self) -> str:
        return "<Memory profile-scoped caller evidence>"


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

    def _bind_caller_activation(
        self,
        *,
        caller_activation: ActivatedPluginManifestDigest,
    ) -> None:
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
            from branespace.app.services.memory_operations.active_generation_pin_values import (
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
        from branespace.app.services.memory_operations.active_generation_pin_values import (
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
        from branespace.app.services.memory_operations.active_generation_pin_values import (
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


def _begin_memory_recall_profile_caller_construction(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfileCallerConstructionClaim:
    evidence = _build_caller_evidence(
        outer_prebinding=outer_prebinding,
        selections=selections,
        role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
        capability_name=MEMORY_RECALL_CAPABILITY_NAME,
    )
    return _MemoryRecallProfileCallerConstructionClaim(
        _guard=_CONSTRUCTION_GUARD,
        evidence=evidence,
    )


def _begin_memory_observe_profile_caller_construction(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryObservePrebindingSelection, ...],
) -> _MemoryObserveProfileCallerConstructionClaim:
    evidence = _build_caller_evidence(
        outer_prebinding=outer_prebinding,
        selections=selections,
        role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
    )
    return _MemoryObserveProfileCallerConstructionClaim(
        _guard=_CONSTRUCTION_GUARD,
        evidence=evidence,
    )


def _finalize_memory_profile_scoped_callers(
    *,
    recall_claim: _MemoryRecallProfileCallerConstructionClaim,
    observe_claim: _MemoryObserveProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
) -> tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]:
    """Finalize both Memory lanes against one exact outer state or revoke both."""
    recall_seal: _FinalizedMemoryRecallCallerSeal | None = None
    observe_seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        if (
            type(recall_claim) is not _MemoryRecallProfileCallerConstructionClaim
            or type(observe_claim) is not _MemoryObserveProfileCallerConstructionClaim
        ):
            raise _unavailable()
        if recall_claim._outer_prebinding_for_joint_finalization(
            plan=recall_plan
        ) is not observe_claim._outer_prebinding_for_joint_finalization(plan=observe_plan):
            raise _unavailable()
        recall_seal = _finalize_memory_recall_profile_caller(
            claim=recall_claim,
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_seal = _finalize_memory_observe_profile_caller(
            claim=observe_claim,
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        recall_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        return recall_seal, observe_seal
    except BaseException:
        if type(recall_seal) is _FinalizedMemoryRecallCallerSeal:
            recall_seal._revoke()
        if type(observe_seal) is _FinalizedMemoryObserveCallerSeal:
            observe_seal._revoke()
        if type(recall_claim) is _MemoryRecallProfileCallerConstructionClaim:
            recall_claim._revoke()
        if type(observe_claim) is _MemoryObserveProfileCallerConstructionClaim:
            observe_claim._revoke()
        raise


def _finalize_memory_recall_profile_caller(
    *,
    claim: _MemoryRecallProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryRecallPlan,
) -> _FinalizedMemoryRecallCallerSeal:
    if type(claim) is not _MemoryRecallProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryRecallCallerSeal | None = None
    try:
        _validate_final_plan(
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        seal = _FinalizedMemoryRecallCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryRecallCallerSeal:
            seal._revoke()
        claim._revoke()
        raise


def _finalize_memory_observe_profile_caller(
    *,
    claim: _MemoryObserveProfileCallerConstructionClaim,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryObservePlan,
) -> _FinalizedMemoryObserveCallerSeal:
    if type(claim) is not _MemoryObserveProfileCallerConstructionClaim:
        raise _unavailable()
    evidence = claim._take_for_finalization(plan=plan)
    seal: _FinalizedMemoryObserveCallerSeal | None = None
    try:
        _validate_final_plan(
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        seal = _FinalizedMemoryObserveCallerSeal(
            _guard=_FINAL_SEAL_GUARD,
            evidence=evidence,
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        claim._complete_finalization(evidence, seal)
        return seal
    except BaseException:
        if type(seal) is _FinalizedMemoryObserveCallerSeal:
            seal._revoke()
        claim._revoke()
        raise


def _build_caller_evidence(
    *,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    role: str,
    capability_name: str,
) -> _ProfileScopedCallerEvidence:
    try:
        _revalidate_outer_prebinding(outer_prebinding)
        snapshots = _selection_snapshots(
            selections=selections,
            capability_name=capability_name,
        )
        evidence = _ProfileScopedCallerEvidence(
            outer_prebinding=outer_prebinding,
            selections=selections,
            selection_snapshots=snapshots,
            role=role,
            capability_name=capability_name,
        )
        _revalidate_stored_caller_evidence(evidence)
        return evidence
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_caller_evidence(
    *,
    evidence: _ProfileScopedCallerEvidence,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
) -> None:
    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or outer_prebinding is not evidence.outer_prebinding
            or selections is not evidence.selections
        ):
            raise ValueError
        _revalidate_stored_caller_evidence(evidence)
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_stored_caller_evidence(evidence: _ProfileScopedCallerEvidence) -> None:
    try:
        if type(evidence) is not _ProfileScopedCallerEvidence:
            raise ValueError
        _revalidate_outer_prebinding(evidence.outer_prebinding)
        current_snapshots = _selection_snapshots(
            selections=evidence.selections,
            capability_name=evidence.capability_name,
        )
        if current_snapshots != evidence.selection_snapshots:
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _revalidate_outer_prebinding(
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
) -> None:
    from branespace.app.services.agent_runs.memory_aware_bindings import (
        _AgentRunMemoryAwareOuterPrebinding,
    )

    if type(outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding:
        raise _unavailable()
    try:
        outer_prebinding._revalidate_currentness()
    except Exception:
        raise _unavailable() from None


def _selection_snapshots(
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...]
    | tuple[_MemoryObservePrebindingSelection, ...],
    capability_name: str,
) -> tuple[_MemoryRecallPrebindingSelection, ...] | tuple[_MemoryObservePrebindingSelection, ...]:
    from branespace.app.services.memory_operations.active_generation_pin_values import (
        _MemoryObservePrebindingSelection,
        _MemoryRecallPrebindingSelection,
        _snapshot_prebinding_selection,
    )

    selection_type: type[_MemoryRecallPrebindingSelection] | type[_MemoryObservePrebindingSelection]
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        selection_type = _MemoryRecallPrebindingSelection
        minimum = AGENT_RUN_MEMORY_RECALL_MINIMUM_PARTICIPANTS
        maximum = AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS
    elif capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
        selection_type = _MemoryObservePrebindingSelection
        minimum = AGENT_RUN_MEMORY_OBSERVE_MINIMUM_PARTICIPANTS
        maximum = AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS
    else:
        raise ValueError
    if (
        type(selections) is not tuple
        or not minimum <= len(selections) <= maximum
        or any(type(selection) is not selection_type for selection in selections)
    ):
        raise ValueError
    if tuple(selection.participant_ordinal for selection in selections) != tuple(
        range(len(selections))
    ) or len({selection.provider_id for selection in selections}) != len(selections):
        raise ValueError
    return tuple(_snapshot_prebinding_selection(selection) for selection in selections)


def _validate_admission_plan(
    *,
    evidence: _ProfileScopedCallerEvidence,
    caller_activation: ActivatedPluginManifestDigest,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> None:
    from branespace.app.services.memory_operations.plans import (
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )

    try:
        if type(evidence) is not _ProfileScopedCallerEvidence:
            raise ValueError
        if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME:
            plan_type = PreparedMemoryRecallPlan
            participant_type = PreparedMemoryRecallParticipant
        elif evidence.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
            plan_type = PreparedMemoryObservePlan
            participant_type = PreparedMemoryObserveParticipant
        else:
            raise ValueError
        if type(plan) is not plan_type or plan.caller_activation is not caller_activation:
            raise ValueError
        plan.__post_init__()
        evidence.outer_prebinding._revalidate_memory_plan_caller_activation(caller_activation)
        current_snapshots = _selection_snapshots(
            selections=evidence.selections,
            capability_name=evidence.capability_name,
        )
        if current_snapshots != evidence.selection_snapshots or len(plan.participants) != len(
            evidence.selection_snapshots
        ):
            raise ValueError
        for participant, snapshot in zip(
            plan.participants,
            evidence.selection_snapshots,
            strict=True,
        ):
            if type(participant) is not participant_type:
                raise ValueError
            participant.__post_init__()
            if (
                participant.caller_activation is not caller_activation
                or not _prepared_selection_matches_prebinding(
                    participant=participant,
                    snapshot=snapshot,
                    capability_name=evidence.capability_name,
                )
            ):
                raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _validate_final_plan(
    *,
    evidence: _ProfileScopedCallerEvidence,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> None:
    from branespace.app.services.memory_operations.plans import (
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )

    try:
        if (
            type(evidence) is not _ProfileScopedCallerEvidence
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        ):
            raise ValueError
        _revalidate_outer_prebinding(evidence.outer_prebinding)
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            authority_scope,
            binding,
        )
        if evidence.capability_name == MEMORY_RECALL_CAPABILITY_NAME:
            plan_type = PreparedMemoryRecallPlan
            participant_type = PreparedMemoryRecallParticipant
            binding_field = "memory_recall_providers"
            authority_field = "memory_recall_authority_scopes"
        elif evidence.capability_name == MEMORY_OBSERVE_CAPABILITY_NAME:
            plan_type = PreparedMemoryObservePlan
            participant_type = PreparedMemoryObserveParticipant
            binding_field = "memory_observe_providers"
            authority_field = "memory_observe_authority_scopes"
        else:
            raise ValueError
        if type(plan) is not plan_type:
            raise ValueError
        plan.__post_init__()
        evidence.outer_prebinding._revalidate_memory_plan_caller_activation(plan.caller_activation)
        evidence.outer_prebinding._revalidate_outer_binding_roles(binding)
        if len(plan.participants) != len(evidence.selection_snapshots):
            raise ValueError
        for participant, snapshot in zip(
            plan.participants,
            evidence.selection_snapshots,
            strict=True,
        ):
            if type(participant) is not participant_type:
                raise ValueError
            participant.__post_init__()
            if (
                participant.caller_activation is not plan.caller_activation
                or not _prepared_selection_matches_prebinding(
                    participant=participant,
                    snapshot=snapshot,
                    capability_name=evidence.capability_name,
                )
            ):
                raise ValueError
        expected_binding_entries = tuple(
            {
                "role": evidence.role,
                "binding": participant.binding.payload,
                "binding_digest": participant.binding.digest,
                "authority_scope_schema_id": participant.authority_scope.schema_id,
                "authority_scope_digest": participant.authority_scope.digest,
            }
            for participant in plan.participants
        )
        if tuple(binding.payload[binding_field]) != expected_binding_entries:
            raise ValueError
        expected_authority_entries = tuple(
            {
                "role": evidence.role,
                "participant_ordinal": participant.selection.participant_ordinal,
                "participant_required": participant.selection.participant_required,
                "authority_scope_schema_id": participant.authority_scope.schema_id,
                "authority_scope": participant.authority_scope.payload,
            }
            for participant in plan.participants
        )
        if tuple(authority_scope.payload[authority_field]) != expected_authority_entries:
            raise ValueError
    except _MemoryProfileScopedCallerUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _prepared_selection_matches_prebinding(
    *,
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
    snapshot: _MemoryRecallPrebindingSelection | _MemoryObservePrebindingSelection,
    capability_name: str,
) -> bool:
    selection = participant.selection
    common_matches = (
        selection.provider_id == snapshot.provider_id
        and selection.participant_ordinal == snapshot.participant_ordinal
        and selection.participant_required is snapshot.participant_required
        and selection.memory_scope == snapshot.memory_scope
        and selection.recipient == snapshot.recipient
        and selection.downstream_flow == snapshot.downstream_flow
        and selection.policy == snapshot.policy
        and selection.limits == snapshot.limits
        and selection.dependency.dependency_id == snapshot.dependency_id
    )
    if not common_matches:
        return False
    if capability_name == MEMORY_RECALL_CAPABILITY_NAME:
        return True
    retention = selection.dependency.retention_inference
    expected_retention = snapshot.retention_inference
    if retention is None or expected_retention is None:
        return retention is expected_retention
    return (
        type(retention) is type(expected_retention)
        and retention == expected_retention
        and retention.payload == expected_retention.payload
        and retention.digest == expected_retention.digest
    )


def _unavailable() -> _MemoryProfileScopedCallerUnavailable:
    return _MemoryProfileScopedCallerUnavailable(_PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON)


def _raise_admission_failure(error: BaseException) -> NoReturn:
    if isinstance(error, _MemoryProfileScopedCallerUnavailable):
        raise error
    if isinstance(error, Exception):
        raise _unavailable() from None
    raise error
