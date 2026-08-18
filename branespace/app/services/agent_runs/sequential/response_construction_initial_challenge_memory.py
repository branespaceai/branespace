"""Exact selected-v2 Memory joins for initial challenge ownership."""

from __future__ import annotations

from contextlib import suppress
from threading import RLock

from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
    SequentialRunResponseConstructionInitialCurrentnessCustody,
    SequentialRunResponseConstructionInitialCurrentnessResult,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
    _require_sequential_response_construction_initial_memory_owner_mode,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)

_REGISTRY_OWNER_GUARD = object()
_MEMORY_UNAVAILABLE = "selected v2 initial Run Memory custody is unavailable."


class _SequentialResponseConstructionInitialRegistryOwner:
    __slots__ = ("_currentness", "_lock", "_memory_owner")

    def __init__(
        self,
        *,
        _guard: object,
        currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
        memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
    ) -> None:
        if (
            _guard is not _REGISTRY_OWNER_GUARD
            or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or (
                memory_owner is not None
                and type(memory_owner) is not SequentialResponseConstructionBoundMemoryInitialOwner
            )
        ):
            del _guard, currentness, memory_owner
            raise TypeError(_MEMORY_UNAVAILABLE) from None
        self._currentness = currentness
        self._memory_owner = memory_owner
        self._lock = RLock()

    def _revoke_for_live_challenge_registry(self) -> None:
        with self._lock:
            currentness = self._currentness
            memory_owner = self._memory_owner
        failed = False
        if currentness is not None:
            try:
                currentness._revoke_for_live_challenge_registry()
            except BaseException:
                failed = True
            else:
                with self._lock:
                    if self._currentness is currentness:
                        self._currentness = None
        if memory_owner is not None:
            try:
                memory_owner._revoke_for_live_challenge_registry()
            except BaseException:
                failed = True
            else:
                with self._lock:
                    if self._memory_owner is memory_owner:
                        self._memory_owner = None
        if failed:
            raise RuntimeError(_MEMORY_UNAVAILABLE) from None


def _mint_initial_registry_owner(
    *,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
) -> _SequentialResponseConstructionInitialRegistryOwner:
    return _SequentialResponseConstructionInitialRegistryOwner(
        _guard=_REGISTRY_OWNER_GUARD,
        currentness=currentness,
        memory_owner=memory_owner,
    )


def _require_exact_initial_memory_owner(
    *,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
) -> SequentialResponseConstructionBoundMemoryInitialOwner | None:
    return _require_sequential_response_construction_initial_memory_owner_mode(
        binding=binding,
        authority_scope=authority_scope,
        prepare_result=prepare_result,
        memory_owner=memory_owner,
    )


def _inspect_initial_memory_owner(
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    try:
        exact = _require_exact_initial_memory_owner(
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            memory_owner=memory_owner,
        )
        if exact is None:
            return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN
        state = exact.inspect_for_consumption(
            challenge=challenge,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
        )
    except Exception:
        state = "memory_owner_unavailable"
    if state == "current":
        return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN
    code = (
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
        if state == "generation_changed"
        else SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
    )
    return SequentialRunResponseConstructionInitialCurrentnessResult("drift", code)


def _revoke_initial_memory_owner(
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
) -> None:
    if memory_owner is not None:
        with suppress(BaseException):
            memory_owner.revoke()


def _revoke_initial_currentness_attempt(custody: object) -> bool:
    try:
        if type(custody) is not SequentialRunResponseConstructionInitialCurrentnessCustody:
            return True
        with custody._lock:
            delegate = custody._transferred_cleanup_delegate
            if custody._state == "revoked":
                _scrub_revoked_initial_currentness(custody)
                return False
            if delegate is not None:
                if custody._state == "revoking_transferred":
                    return True
                custody._state = "revoking_transferred"
                computer = None
            elif custody._state == "transferred":
                return False
            elif custody._state == "ready":
                computer = custody._composition.computer
                custody._state = "revoking"
            else:
                return True
        failed = False
        if delegate is not None:
            try:
                delegate._revoke_for_live_challenge_registry()
            except BaseException:
                failed = True
            else:
                with suppress(BaseException), delegate._lock:
                    custody._resource_quarantined = (  # type: ignore[attr-defined]
                        custody._resource_quarantined  # type: ignore[attr-defined]
                        or delegate._resource_quarantined
                    )
        else:
            complete, quarantined = _revoke_initial_computer_or_quarantine_evidence_attempt(
                computer
            )
            if not complete:
                failed = True
            elif quarantined:
                with custody._lock:
                    custody._resource_quarantined = True
        if failed:
            with custody._lock:
                custody._state = "transferred" if delegate is not None else "ready"
            return True
        with custody._lock:
            custody._state = "revoked"
            _scrub_revoked_initial_currentness(custody)
        return False
    except BaseException:
        with suppress(BaseException), custody._lock:  # type: ignore[attr-defined]
            if custody._state != "revoked":  # type: ignore[attr-defined]
                custody._state = (  # type: ignore[attr-defined]
                    "transferred"
                    if custody._transferred_cleanup_delegate is not None  # type: ignore[attr-defined]
                    else "ready"
                )
        return True


def _scrub_revoked_initial_currentness(custody: object) -> None:
    custody._transferred_cleanup_delegate = None  # type: ignore[attr-defined]
    custody._composition = None  # type: ignore[attr-defined]
    custody._mounted_loading_result = None  # type: ignore[attr-defined]


def _revoke_initial_computer_or_quarantine_attempt(computer: object) -> bool:
    complete, _quarantined = _revoke_initial_computer_or_quarantine_evidence_attempt(computer)
    return complete


def _revoke_initial_computer_or_quarantine_evidence_attempt(
    computer: object,
) -> tuple[bool, bool]:
    try:
        computer._revoke_initial_challenge_preparation()  # type: ignore[attr-defined]
        return True, False
    except BaseException:
        pass
    try:
        with computer._lock:  # type: ignore[attr-defined]
            if computer._used:  # type: ignore[attr-defined]
                return True, False
            prepared = computer._prepared_resource  # type: ignore[attr-defined]
            computer._catalog.retain_process_local_quarantine(  # type: ignore[attr-defined]
                prepared,
            )
            computer._used = True  # type: ignore[attr-defined]
        return True, True
    except BaseException:
        return False, False


__all__: tuple[str, ...] = ()
