"""Private one-use owner for a prepared selected-v2 Run composition."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Lock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
    _require_sequential_response_construction_initial_memory_owner_mode,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _SequentialPreparationSurface,
    _surface_authority_scope,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)

_PREPARATION_UNAVAILABLE = "selected v2 sequential Run preparation is unavailable."
_PREPARED_OWNER_GUARD = object()


@dataclass(frozen=True, slots=True, repr=False)
class _InitialChallengeRegistrationInputs:
    app_home: Path
    surface: _SequentialPreparationSurface
    authority_scope: str
    prepare_result: SequentialRunResponseConstructionPrepareResult
    binding: SequentialAgentRunBinding
    outer_authority: SequentialAgentRunAuthorityScope
    computer_policy: SequentialRunComputerPolicy
    computer_limits: SequentialRunComputerLimits
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None
    issued_at: str


class _InitialChallengeRegistrationCustody:
    """Exact cleanup authority until one durable challenge owner is registered."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_computer_limits",
        "_computer_policy",
        "_currentness",
        "_issued_at",
        "_lock",
        "_memory_owner",
        "_owner_thread_id",
        "_prepare_result",
        "_preparation_attempt_ack_seal",
        "_state",
        "_surface",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        surface: _SequentialPreparationSurface,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
        currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
        memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
        issued_at: str,
    ) -> None:
        if _guard is not _PREPARED_OWNER_GUARD or not _exact_owner_inputs(
            app_home=app_home,
            surface=surface,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
            currentness=currentness,
            memory_owner=memory_owner,
            issued_at=issued_at,
        ):
            del _guard, app_home, surface, prepare_result, binding, authority_scope
            del computer_policy, computer_limits, currentness, memory_owner, issued_at
            raise TypeError(_PREPARATION_UNAVAILABLE) from None
        self._app_home = app_home
        self._surface = surface
        self._prepare_result = prepare_result
        self._preparation_attempt_ack_seal = None
        self._binding = binding
        self._authority_scope = authority_scope
        self._computer_policy = computer_policy
        self._computer_limits = computer_limits
        self._currentness = currentness
        self._memory_owner = memory_owner
        self._issued_at = issued_at
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._state = "ready"

    def _borrow_for_initial_challenge(
        self,
        *,
        surface: _SequentialPreparationSurface,
    ) -> _InitialChallengeRegistrationInputs:
        inputs = _registration_inputs_attempt(self, surface=surface)
        del self, surface
        if inputs is None:
            raise RuntimeError(_PREPARATION_UNAVAILABLE) from None
        return inputs

    def transfer_after_registered(self) -> None:
        transferred = _registration_transfer_attempt(self)
        del self
        if not transferred:
            raise RuntimeError(_PREPARATION_UNAVAILABLE) from None

    def revoke_before_registered(self) -> None:
        failed = _registration_revoke_attempt(self)
        del self
        if failed:
            raise RuntimeError(_PREPARATION_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 initial challenge registration custody token=redacted>"


class PreparedSequentialRunResponseConstructionComposition:
    """One-use exact v2 composition awaiting a local challenge owner."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_claimed",
        "_computer_limits",
        "_computer_policy",
        "_currentness",
        "_issued_at",
        "_lock",
        "_memory_owner",
        "_owner_thread_id",
        "_prepare_result",
        "_registration_delegate",
        "_surface",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        surface: _SequentialPreparationSurface,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
        currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
        memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
        issued_at: str,
    ) -> None:
        if _guard is not _PREPARED_OWNER_GUARD or not _exact_owner_inputs(
            app_home=app_home,
            surface=surface,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
            currentness=currentness,
            memory_owner=memory_owner,
            issued_at=issued_at,
        ):
            del _guard, app_home, surface, prepare_result, binding, authority_scope
            del computer_policy, computer_limits, currentness, memory_owner, issued_at
            raise TypeError(_PREPARATION_UNAVAILABLE) from None
        self._app_home = app_home
        self._surface = surface
        self._prepare_result = prepare_result
        self._binding = binding
        self._authority_scope = authority_scope
        self._computer_policy = computer_policy
        self._computer_limits = computer_limits
        self._currentness = currentness
        self._memory_owner = memory_owner
        self._issued_at = issued_at
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._claimed = False
        self._registration_delegate = None

    def _claim_for_initial_challenge(
        self,
        *,
        surface: _SequentialPreparationSurface,
    ) -> _InitialChallengeRegistrationCustody:
        claimed = _prepared_owner_claim_attempt(self, surface=surface)
        del self, surface
        if claimed is None:
            raise RuntimeError(_PREPARATION_UNAVAILABLE) from None
        return claimed

    def _revoke_unclaimed(self) -> None:
        failed = _prepared_owner_revoke_attempt(self)
        del self
        if failed:
            raise RuntimeError(_PREPARATION_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_PREPARATION_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<prepared selected v2 sequential Run token=redacted>"


class SequentialRunResponseConstructionPreparationState(StrEnum):
    PREPARED = "prepared"
    CLEANUP_REQUIRED = "cleanup_required"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionPreparationResult:
    """Closed content-free result for the pre-persistence boundary."""

    state: SequentialRunResponseConstructionPreparationState

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunResponseConstructionPreparationState:
            raise ValueError(_PREPARATION_UNAVAILABLE)

    def __repr__(self) -> str:
        return f"<selected v2 sequential Run preparation state={self.state.value}>"


_PREPARED_PREPARATION_RESULT = SequentialRunResponseConstructionPreparationResult(
    SequentialRunResponseConstructionPreparationState.PREPARED
)
_CLEANUP_REQUIRED_PREPARATION_RESULT = SequentialRunResponseConstructionPreparationResult(
    SequentialRunResponseConstructionPreparationState.CLEANUP_REQUIRED
)
_UNAVAILABLE_PREPARATION_RESULT = SequentialRunResponseConstructionPreparationResult(
    SequentialRunResponseConstructionPreparationState.UNAVAILABLE
)


def _mint_prepared_sequential_run_response_construction_composition(
    *,
    app_home: Path,
    surface: _SequentialPreparationSurface,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
    issued_at: str,
) -> PreparedSequentialRunResponseConstructionComposition:
    return PreparedSequentialRunResponseConstructionComposition(
        _guard=_PREPARED_OWNER_GUARD,
        app_home=app_home,
        surface=surface,
        prepare_result=prepare_result,
        binding=binding,
        authority_scope=authority_scope,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        currentness=currentness,
        memory_owner=memory_owner,
        issued_at=issued_at,
    )


def _exact_owner_inputs(**values: object) -> bool:
    try:
        app_home = values["app_home"]
        surface = values["surface"]
        prepare_result = values["prepare_result"]
        binding = values["binding"]
        authority_scope = values["authority_scope"]
        computer_policy = values["computer_policy"]
        computer_limits = values["computer_limits"]
        currentness = values["currentness"]
        memory_owner = values["memory_owner"]
        issued_at = values["issued_at"]
        if (
            not isinstance(app_home, Path)
            or type(surface) is not _SequentialPreparationSurface
            or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(computer_policy) is not SequentialRunComputerPolicy
            or type(computer_limits) is not SequentialRunComputerLimits
            or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or type(issued_at) is not str
            or prepare_result.plan.payload["issued_at"] != issued_at
        ):
            return False
        currentness._require_exact_initial_inputs(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        _require_sequential_response_construction_initial_memory_owner_mode(
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            memory_owner=memory_owner,  # type: ignore[arg-type]
        )
        return True
    except BaseException:
        return False


def _registration_inputs_attempt(
    custody: object,
    *,
    surface: object,
) -> _InitialChallengeRegistrationInputs | None:
    try:
        if (
            type(custody) is not _InitialChallengeRegistrationCustody
            or type(surface) is not _SequentialPreparationSurface
            or get_ident() != custody._owner_thread_id
        ):
            return None
        with custody._lock:
            if custody._state != "ready" or surface is not custody._surface:
                return None
            inputs = _InitialChallengeRegistrationInputs(
                app_home=custody._app_home,
                surface=custody._surface,
                authority_scope=_surface_authority_scope(
                    surface,
                    app_home=custody._app_home,
                ),
                prepare_result=custody._prepare_result,
                binding=custody._binding,
                outer_authority=custody._authority_scope,
                computer_policy=custody._computer_policy,
                computer_limits=custody._computer_limits,
                currentness=custody._currentness,
                memory_owner=custody._memory_owner,
                issued_at=custody._issued_at,
            )
            custody._state = "registering"
            return inputs
    except BaseException:
        return None


def _registration_transfer_attempt(custody: object) -> bool:
    try:
        if (
            type(custody) is not _InitialChallengeRegistrationCustody
            or get_ident() != custody._owner_thread_id
        ):
            return False
        with custody._lock:
            if custody._state != "registering":
                return False
            custody._app_home = None
            custody._surface = None
            custody._prepare_result = None
            custody._binding = None
            custody._authority_scope = None
            custody._computer_policy = None
            custody._computer_limits = None
            custody._currentness = None
            custody._memory_owner = None
            custody._issued_at = None
            custody._state = "transferred"
            return True
    except BaseException:
        return False


def _registration_revoke_attempt(custody: object) -> bool:
    try:
        if (
            type(custody) is not _InitialChallengeRegistrationCustody
            or get_ident() != custody._owner_thread_id
        ):
            return True
        with custody._lock:
            if custody._state == "revoked":
                return False
            if custody._state not in {"ready", "registering", "cleanup_pending"}:
                return True
            currentness = custody._currentness
            memory_owner = custody._memory_owner
            custody._state = "revoking"
        if currentness is not None:
            try:
                currentness._revoke_for_live_challenge_registry()
            except BaseException:
                pass
            else:
                with custody._lock:
                    if custody._currentness is currentness:
                        custody._currentness = None
        if memory_owner is not None:
            try:
                memory_owner._revoke_for_live_challenge_registry()
            except BaseException:
                pass
            else:
                with custody._lock:
                    if custody._memory_owner is memory_owner:
                        custody._memory_owner = None
        with custody._lock:
            if custody._currentness is not None or custody._memory_owner is not None:
                custody._state = "cleanup_pending"
                return True
            custody._app_home = None
            custody._surface = None
            custody._prepare_result = None
            custody._binding = None
            custody._authority_scope = None
            custody._computer_policy = None
            custody._computer_limits = None
            custody._issued_at = None
            custody._state = "revoked"
            return False
    except BaseException:
        try:
            with custody._lock:  # type: ignore[attr-defined]
                custody._state = "cleanup_pending"  # type: ignore[attr-defined]
        except BaseException:
            pass
        return True


def _prepared_owner_claim_attempt(
    owner: object,
    *,
    surface: object,
) -> _InitialChallengeRegistrationCustody | None:
    try:
        if (
            type(owner) is not PreparedSequentialRunResponseConstructionComposition
            or type(surface) is not _SequentialPreparationSurface
            or get_ident() != owner._owner_thread_id
        ):
            return None
        with owner._lock:
            if owner._claimed:
                if (
                    owner._claimed is True
                    and type(owner._registration_delegate) is _InitialChallengeRegistrationCustody
                    and surface is owner._registration_delegate._surface
                ):
                    return owner._registration_delegate
                return None
            if surface is not owner._surface:
                return None
            prepare_result = owner._prepare_result
            binding = owner._binding
            authority_scope = owner._authority_scope
            parsed = parse_sequential_run_response_construction_prepare_result(
                prepare_result.to_transport_payload()
            )
            initiator = AgentRunInitiator.for_local_operator(command_origin=surface.command_origin)
            expected_authority = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=prepare_result.plan_commitment,
            )
            if (
                parsed.to_transport_payload() != prepare_result.to_transport_payload()
                or prepare_result.plan.payload["command_origin"] != surface.command_origin
                or prepare_result.plan.payload["authority_scope"]
                != _surface_authority_scope(surface, app_home=owner._app_home)
                or authority_scope != expected_authority
                or authority_scope.digest != expected_authority.digest
                or not _exact_owner_inputs(
                    app_home=owner._app_home,
                    surface=surface,
                    prepare_result=prepare_result,
                    binding=binding,
                    authority_scope=authority_scope,
                    computer_policy=owner._computer_policy,
                    computer_limits=owner._computer_limits,
                    currentness=owner._currentness,
                    memory_owner=owner._memory_owner,
                    issued_at=owner._issued_at,
                )
            ):
                return None
            registration = _InitialChallengeRegistrationCustody(
                _guard=_PREPARED_OWNER_GUARD,
                app_home=owner._app_home,
                surface=owner._surface,
                prepare_result=prepare_result,
                binding=binding,
                authority_scope=authority_scope,
                computer_policy=owner._computer_policy,
                computer_limits=owner._computer_limits,
                currentness=owner._currentness,
                memory_owner=owner._memory_owner,
                issued_at=owner._issued_at,
            )
            owner._registration_delegate = registration
            owner._claimed = True
            owner._app_home = None
            owner._surface = None
            owner._prepare_result = None
            owner._binding = None
            owner._authority_scope = None
            owner._computer_policy = None
            owner._computer_limits = None
            owner._currentness = None
            owner._memory_owner = None
            owner._issued_at = None
            return registration
    except BaseException:
        return None


def _prepared_owner_revoke_attempt(owner: object) -> bool:
    try:
        if (
            type(owner) is not PreparedSequentialRunResponseConstructionComposition
            or get_ident() != owner._owner_thread_id
        ):
            return True
        with owner._lock:
            registration = owner._registration_delegate
            if type(registration) is not _InitialChallengeRegistrationCustody:
                registration = None
                if owner._claimed is True:
                    return True
            if registration is None:
                if owner._claimed not in {False, "cleanup_pending"}:
                    return True
                currentness = owner._currentness
                memory_owner = owner._memory_owner
                owner._claimed = "revoking"
            else:
                currentness = None
                memory_owner = None
        if registration is not None:
            failed = _registration_revoke_attempt(registration)
            if not failed:
                with owner._lock:
                    if owner._registration_delegate is registration:
                        owner._registration_delegate = None
            return failed
        if currentness is not None:
            try:
                currentness._revoke_for_live_challenge_registry()
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._currentness is currentness:
                        owner._currentness = None
        if memory_owner is not None:
            try:
                memory_owner._revoke_for_live_challenge_registry()
            except BaseException:
                pass
            else:
                with owner._lock:
                    if owner._memory_owner is memory_owner:
                        owner._memory_owner = None
        with owner._lock:
            if owner._currentness is not None or owner._memory_owner is not None:
                owner._claimed = "cleanup_pending"
                return True
            owner._app_home = None
            owner._surface = None
            owner._prepare_result = None
            owner._binding = None
            owner._authority_scope = None
            owner._computer_policy = None
            owner._computer_limits = None
            owner._issued_at = None
            owner._claimed = True
            return False
    except BaseException:
        try:
            if type(owner) is PreparedSequentialRunResponseConstructionComposition:
                with owner._lock:
                    if owner._claimed == "revoking":
                        owner._claimed = "cleanup_pending"
        except BaseException:
            pass
        return True


__all__: tuple[str, ...] = ()
