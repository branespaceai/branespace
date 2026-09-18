"""Opaque finalized Memory caller and participant seals."""

from __future__ import annotations

from threading import RLock
from typing import NoReturn

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _PROFILE_SCOPED_CALLER_UNAVAILABLE_REASON,
    _ProfileScopedCallerEvidence,
    _published_caller_evidence_coordinates,
    _revalidate_published_caller_evidence,
    _revalidate_stored_caller_evidence,
    _unavailable,
    _validate_execution_identity_final_plan,
    _validate_final_plan,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME

__all__: tuple[str, ...] = ()

_FINAL_SEAL_GUARD = object()
_PARTICIPANT_SEAL_GUARD = object()


class _FinalizedProfileCallerSeal:
    __slots__ = (
        "__authority_scope",
        "__binding",
        "__evidence",
        "__execution_identity",
        "__lock",
        "__participant_seals",
        "__plan",
        "__published_evidence",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        evidence: _ProfileScopedCallerEvidence,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        execution_identity: _MemoryProfileCallerExecutionIdentity | None = None,
        binding: AgentRunMemoryAwareBinding | None = None,
        authority_scope: AgentRunMemoryAwareAuthorityScope | None = None,
    ) -> None:
        if _guard is not _FINAL_SEAL_GUARD or type(evidence) is not _ProfileScopedCallerEvidence:
            raise _unavailable()
        identity_backed = type(execution_identity) is _MemoryProfileCallerExecutionIdentity
        legacy_backed = (
            execution_identity is None
            and type(binding) is AgentRunMemoryAwareBinding
            and type(authority_scope) is AgentRunMemoryAwareAuthorityScope
            and evidence.profile == "memory_aware"
        )
        if identity_backed is legacy_backed:
            raise _unavailable()
        self.__evidence = evidence
        self.__execution_identity = execution_identity
        self.__binding = binding
        self.__authority_scope = authority_scope
        self.__plan = plan
        self.__published_evidence = None
        if identity_backed and evidence.profile == "sequential":
            _validate_execution_identity_final_plan(
                evidence=evidence,
                execution_identity=execution_identity,
                plan=plan,
            )
            self.__published_evidence = (
                execution_identity._snapshot_for_plan(plan),
                _published_caller_evidence_coordinates(evidence),
            )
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
        """Legacy adapter for the exact Memory-aware caller identity."""
        try:
            with self.__lock:
                if self.__state != "live" or plan is not self.__plan:
                    raise _unavailable()
                execution_identity = self.__execution_identity
                stored_binding = self.__binding
                stored_authority_scope = self.__authority_scope
                evidence = self.__evidence
            if type(execution_identity) is _MemoryProfileCallerExecutionIdentity:
                execution_identity._require_exact_legacy(
                    binding=binding,
                    authority_scope=authority_scope,
                )
                self._revalidate_execution_identity_and_seal_structure(
                    execution_identity=execution_identity,
                    plan=plan,
                )
            else:
                if binding is not stored_binding or authority_scope is not stored_authority_scope:
                    raise _unavailable()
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
                        or self.__execution_identity is not None
                        or self.__binding is not binding
                        or self.__authority_scope is not authority_scope
                        or self.__plan is not plan
                    ):
                        raise _unavailable()
        except BaseException as error:
            if isinstance(error, Exception):
                raise _unavailable() from None
            raise

    def _revalidate_execution_identity_and_seal_structure(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        """Recheck one closed caller identity and this exact lane seal."""
        with self.__lock:
            if (
                self.__state != "live"
                or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
                or execution_identity is not self.__execution_identity
                or plan is not self.__plan
            ):
                raise _unavailable()
            evidence = self.__evidence
            published = self.__published_evidence
        if evidence.profile != "sequential":
            _revalidate_stored_caller_evidence(evidence)
        if published is not None:
            _revalidate_published_caller_evidence(
                evidence=evidence,
                execution_identity=execution_identity,
                plan=plan,
                snapshot=published[0],
                coordinates=published[1],
            )
        else:
            _validate_execution_identity_final_plan(
                evidence=evidence,
                execution_identity=execution_identity,
                plan=plan,
            )
        with self.__lock:
            if (
                self.__state != "live"
                or self.__evidence is not evidence
                or self.__published_evidence is not published
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
            ):
                raise _unavailable()

    def _bind_execution_identity_for_joint_finalization(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        self._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        execution_identity._require_exact_legacy(
            binding=binding,
            authority_scope=authority_scope,
        )
        execution_identity._revalidate_plan(plan)
        with self.__lock:
            if (
                self.__state != "live"
                or self.__execution_identity is not None
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__plan is not plan
            ):
                raise _unavailable()
            self.__execution_identity = execution_identity
            self.__binding = None
            self.__authority_scope = None
        self._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=plan,
        )

    def _revalidate_coordination_structure(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        """Validate this complete retained lane without participants re-entering its owner."""
        if type(plan) is PreparedMemoryRecallPlan:
            caller_type = _FinalizedMemoryRecallCallerSeal
            participant_type = _MemoryRecallParticipantCallerSeal
        elif type(plan) is PreparedMemoryObservePlan:
            caller_type = _FinalizedMemoryObserveCallerSeal
            participant_type = _MemoryObserveParticipantCallerSeal
        else:
            raise _unavailable()
        if (
            type(self) is not caller_type
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(participant_seals) is not tuple
            or any(type(seal) is not participant_type for seal in participant_seals)
        ):
            raise _unavailable()
        with self.__lock:
            if (
                self.__state != "live"
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
                or self.__participant_seals is not participant_seals
            ):
                raise _unavailable()
            evidence = self.__evidence
            participants = plan.participants
        if type(participants) is not tuple or len(participants) != len(participant_seals):
            raise _unavailable()
        for ordinal, (participant, participant_seal) in enumerate(
            zip(participants, participant_seals, strict=True)
        ):
            if not participant_seal._is_live_for_owner(
                owner=self,
                participant=participant,
                ordinal=ordinal,
            ):
                raise _unavailable()
        self._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=plan,
        )
        with self.__lock:
            if (
                self.__state != "live"
                or self.__evidence is not evidence
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
                or self.__participant_seals is not participant_seals
                or plan.participants is not participants
            ):
                raise _unavailable()

    def _execution_identity_for_coordination(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _MemoryProfileCallerExecutionIdentity:
        with self.__lock:
            if self.__state != "live" or plan is not self.__plan:
                raise _unavailable()
            execution_identity = self.__execution_identity
        if type(execution_identity) is not _MemoryProfileCallerExecutionIdentity:
            raise _unavailable()
        self._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=plan,
        )
        with self.__lock:
            if (
                self.__state != "live"
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
            ):
                raise _unavailable()
        return execution_identity

    def _evidence_for_construction_pair_transfer(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> _ProfileScopedCallerEvidence:
        self._revalidate_execution_identity_and_seal_structure(
            execution_identity=execution_identity,
            plan=plan,
        )
        with self.__lock:
            if (
                self.__state != "live"
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
            ):
                raise _unavailable()
            return self.__evidence

    def _ordered_participant_seals(
        self,
    ) -> (
        tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...]
    ):
        with self.__lock:
            plan = self.__plan
        self.__revalidate_stored_seal(plan=plan)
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
            plan = self.__plan
            participant_seals = self.__participant_seals
        self.__revalidate_stored_seal(plan=plan)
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

    def __revalidate_stored_seal(
        self,
        *,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        with self.__lock:
            execution_identity = self.__execution_identity
            binding = self.__binding
            authority_scope = self.__authority_scope
        if type(execution_identity) is _MemoryProfileCallerExecutionIdentity:
            self._revalidate_execution_identity_and_seal_structure(
                execution_identity=execution_identity,
                plan=plan,
            )
            return
        if (
            type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        ):
            raise _unavailable()
        self._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )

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
