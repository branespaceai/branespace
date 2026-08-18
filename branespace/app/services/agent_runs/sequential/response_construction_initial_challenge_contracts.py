"""Private selected-v2 initial challenge owner contracts."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from os import getpid
from pathlib import Path
from threading import Lock, current_thread, get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_memory import (
    _require_exact_initial_memory_owner,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_preparation_owner import (
    _InitialChallengeRegistrationCustody,
)
from branespace.kernel.domain.agents import sequential_http_idempotency as _http_inputs
from branespace.kernel.domain.agents.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

_CHALLENGE_UNAVAILABLE = "selected v2 initial Run challenge is unavailable."
_PREPARED_OWNER_GUARD = object()
_PREPARED_HTTP_OWNER_GUARD = object()
_APPROVED_OWNER_GUARD = object()
_APPROVAL_DENIED_INVALIDATION_CODES = frozenset(
    {
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PREDICATE_CHANGED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
    }
)


def _challenge_owner_context_is_current(owner: object) -> bool:
    return (
        getpid() == owner._owner_process_id  # type: ignore[attr-defined]
        and current_thread() is owner._owner_thread  # type: ignore[attr-defined]
        and get_ident() == owner._owner_thread_id  # type: ignore[attr-defined]
    )


class _OpaqueChallengeOwner:
    __slots__ = ()

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_CHALLENGE_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_CHALLENGE_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_CHALLENGE_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_CHALLENGE_UNAVAILABLE) from None


class SequentialRunResponseConstructionInitialChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    CLEANUP_REQUIRED = "cleanup_required"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialRunResponseConstructionInitialChallengeState(StrEnum):
    APPROVED = "approved"
    APPROVAL_DENIED = "approval_denied"
    CHALLENGE_EXPIRED = "challenge_expired"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class PreparedLocalCliSequentialResponseConstructionRun(_OpaqueChallengeOwner):
    __slots__ = (
        "_approval_destination",
        "_approval_seal",
        "_app_home",
        "_authority_scope",
        "_binding",
        "_computer_limits",
        "_computer_policy",
        "_lock",
        "_memory_owner",
        "_owner_process_id",
        "_owner_thread",
        "_owner_thread_id",
        "_prepare_result",
        "_prepared_challenge",
        "_presenter_decision",
        "_state",
    )

    def __init__(self, *, _guard: object, **values: object) -> None:
        owner_lock = Lock()
        valid = _valid_prepared_owner_inputs(_guard=_guard, **values)
        if not valid:
            del _guard, values, owner_lock
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None
        self._app_home = values["app_home"]
        self._prepare_result = values["prepare_result"]
        self._prepared_challenge = values["prepared_challenge"]
        self._binding = values["binding"]
        self._authority_scope = values["authority_scope"]
        self._computer_policy = values["computer_policy"]
        self._computer_limits = values["computer_limits"]
        self._memory_owner = values["memory_owner"]
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._owner_thread_id = get_ident()
        self._lock = owner_lock
        self._state = "ready"
        self._approval_destination = None
        self._approval_seal = None
        self._presenter_decision = None

    def _claim_for_presentation(
        self,
        *,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ):
        from .response_construction_approved_session_handoff import (
            _borrow_prepared_response_construction_approval_source,
        )

        claimed = _borrow_prepared_response_construction_approval_source(
            self,
            destination=destination,
        )
        del self, destination
        if claimed is None:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None
        return claimed

    def _complete_approval_abandon(
        self,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ) -> None:
        from .response_construction_approved_session_handoff import (
            _complete_prepared_response_construction_approval_abandon,
        )

        completed = _complete_prepared_response_construction_approval_abandon(
            self,
            destination=destination,
        )
        del self, destination
        if not completed:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<prepared local CLI selected v2 sequential Run token=redacted>"


class PreparedLocalHttpSequentialResponseConstructionRun(_OpaqueChallengeOwner):
    """Caller-preopened exact HTTP source for one selected-v2 challenge."""

    __slots__ = (
        "_approval_destination",
        "_approval_seal",
        "_app_home",
        "_authority_scope",
        "_binding",
        "_computer_limits",
        "_computer_policy",
        "_lock",
        "_memory_owner",
        "_owner_process_id",
        "_owner_thread",
        "_owner_thread_id",
        "_prepare_result",
        "_prepared_challenge",
        "_presenter_decision",
        "_registration_source",
        "_state",
    )

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _PREPARED_HTTP_OWNER_GUARD:
            del _guard
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._state = "new"
        self._registration_source = None
        self._app_home = None
        self._prepare_result = None
        self._prepared_challenge = None
        self._binding = None
        self._authority_scope = None
        self._computer_policy = None
        self._computer_limits = None
        self._memory_owner = None
        self._approval_destination = None
        self._approval_seal = None
        self._presenter_decision = None

    def _bind_preparation_registration(
        self,
        *,
        registration: _InitialChallengeRegistrationCustody,
    ) -> None:
        bound = _bind_prepared_local_http_response_construction_registration(
            self,
            registration=registration,
        )
        del self, registration
        if not bound:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def _deposit_registered_preparation(self, **values: object) -> None:
        deposited = _deposit_prepared_local_http_response_construction_registration(
            self,
            **values,
        )
        del self, values
        if not deposited:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def _publish_registered_preparation(
        self,
        *,
        registration: _InitialChallengeRegistrationCustody,
    ) -> None:
        published = _publish_prepared_local_http_response_construction_registration(
            self,
            registration=registration,
        )
        del self, registration
        if not published:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def _bind_for_verified_approval(
        self,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ):
        from .response_construction_approved_session_handoff import (
            _borrow_prepared_local_http_response_construction_approval_source,
        )

        borrowed = _borrow_prepared_local_http_response_construction_approval_source(
            self,
            destination=destination,
        )
        del self, destination
        if borrowed is None:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None
        return borrowed

    def _deposit_approved(
        self,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> None:
        from .response_construction_approved_session_handoff import (
            _deposit_approved_local_http_response_construction_session_handoff,
        )

        deposited = _deposit_approved_local_http_response_construction_session_handoff(
            self,
            destination=destination,
            challenge=challenge,
        )
        del self, destination, challenge
        if not deposited:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def _publish_approved(
        self,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ) -> None:
        from .response_construction_approved_session_handoff import (
            _publish_approved_local_http_response_construction_session_handoff,
        )

        published = _publish_approved_local_http_response_construction_session_handoff(
            self,
            destination=destination,
        )
        del self, destination
        if not published:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def _complete_approval_abandon(
        self,
        destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    ) -> None:
        from .response_construction_approved_session_handoff import (
            _complete_prepared_local_http_response_construction_approval_abandon,
        )

        completed = _complete_prepared_local_http_response_construction_approval_abandon(
            self,
            destination=destination,
        )
        del self, destination
        if not completed:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return f"<prepared local HTTP selected v2 sequential Run state={self._state}>"


class ApprovedSequentialRunResponseConstructionInitialChallenge(_OpaqueChallengeOwner):
    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_challenge",
        "_computer_limits",
        "_computer_policy",
        "_currentness",
        "_lock",
        "_memory_owner",
        "_owner_process_id",
        "_owner_thread",
        "_owner_thread_id",
        "_source",
        "_source_seal",
        "_state",
        "_session_handoff",
        "_token_custody",
    )

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _APPROVED_OWNER_GUARD:
            del _guard
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None
        self._owner_process_id = getpid()
        self._owner_thread = current_thread()
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._state = "new"
        self._source = None
        self._source_seal = None
        self._session_handoff = None
        self._app_home = None
        self._challenge = None
        self._token_custody = None
        self._currentness = None
        self._binding = None
        self._authority_scope = None
        self._computer_policy = None
        self._computer_limits = None
        self._memory_owner = None

    def _claim_for_session_initialization(self, *, handoff: object):
        from .response_construction_approved_session_handoff import (
            _claim_approved_response_construction_for_session_initialization,
        )

        claimed = _claim_approved_response_construction_for_session_initialization(
            self,
            handoff=handoff,
        )
        del self, handoff
        if claimed is None:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None
        return claimed

    def _admits_local_http_start(
        self,
        *,
        app_home: Path,
        command_input: _http_inputs.SequentialHttpConstructionStartIdempotencyInput,
    ) -> bool:
        from . import response_construction_initial_challenge as _challenge_service

        return _challenge_service._approved_challenge_admits_local_http_start(
            self, app_home=app_home, command_input=command_input
        )

    def _acknowledge_session_initialization(
        self,
        *,
        handoff: object,
        live: object,
        cleanup: object,
    ) -> None:
        from .response_construction_approved_session_handoff import (
            _acknowledge_approved_response_construction_session_handoff,
        )

        acknowledged = _acknowledge_approved_response_construction_session_handoff(
            self,
            handoff=handoff,
            live=live,
            cleanup=cleanup,
        )
        del self, handoff, live, cleanup
        if not acknowledged:
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return f"<approved selected v2 initial challenge handoff state={self._state}>"


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialRunResponseConstructionInitialChallenge:
    state: SequentialRunResponseConstructionInitialChallengePreparationState
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None
    token_custody: SequentialRunResponseConstructionChallengeTokenCustody | None
    live_currentness: SequentialRunResponseConstructionInitialCurrentnessCustody | None
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None = None

    def __post_init__(self) -> None:
        if (
            self.state
            is not SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
            or type(self.challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(self.token_custody)
            is not SequentialRunResponseConstructionChallengeTokenCustody
            or type(self.live_currentness)
            is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or (
                self.memory_owner is not None
                and type(self.memory_owner)
                is not SequentialResponseConstructionBoundMemoryInitialOwner
            )
        ):
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None


@dataclass(frozen=True, slots=True, repr=False)
class LocalCliSequentialResponseConstructionInitialChallengePreparationResult:
    state: SequentialRunResponseConstructionInitialChallengePreparationState
    prepared: PreparedLocalCliSequentialResponseConstructionRun | None = None
    cleanup_custody: _InitialChallengeRegistrationCustody | None = None

    def __post_init__(self) -> None:
        is_prepared = (
            self.state is SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
        )
        needs_cleanup = (
            self.state
            is SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
        )
        if (
            type(self.state)
            is not SequentialRunResponseConstructionInitialChallengePreparationState
            or (
                is_prepared
                and (
                    type(self.prepared) is not PreparedLocalCliSequentialResponseConstructionRun
                    or self.cleanup_custody is not None
                )
            )
            or (
                needs_cleanup
                and (
                    self.prepared is not None
                    or type(self.cleanup_custody) is not _InitialChallengeRegistrationCustody
                )
            )
            or (
                not is_prepared
                and not needs_cleanup
                and (self.prepared is not None or self.cleanup_custody is not None)
            )
        ):
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionInitialChallengeResult:
    state: SequentialRunResponseConstructionInitialChallengeState
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None

    def __post_init__(self) -> None:
        terminal = self.state in {
            SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
            SequentialRunResponseConstructionInitialChallengeState.CHALLENGE_EXPIRED,
        }
        valid_terminal = (
            type(self.challenge) is SequentialRunResponseConstructionSupervisedChallenge
        )
        if valid_terminal:
            valid_terminal = (
                self.state
                is SequentialRunResponseConstructionInitialChallengeState.CHALLENGE_EXPIRED
                and self.challenge.state is SequentialRunSupervisedChallengeState.EXPIRED
            ) or (
                self.state is SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED
                and self.challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
                and self.challenge.invalidation_code in _APPROVAL_DENIED_INVALIDATION_CODES
            )
        valid = type(self.state) is SequentialRunResponseConstructionInitialChallengeState and (
            (terminal and valid_terminal) or (not terminal and self.challenge is None)
        )
        if not valid:
            del self
            raise TypeError(_CHALLENGE_UNAVAILABLE) from None


def _mint_prepared_local_cli_sequential_response_construction_run(
    *,
    app_home: Path,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    prepared_challenge: PreparedSequentialRunResponseConstructionInitialChallenge,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None = None,
) -> PreparedLocalCliSequentialResponseConstructionRun:
    owner = None
    with suppress(Exception):
        owner = PreparedLocalCliSequentialResponseConstructionRun(
            _guard=_PREPARED_OWNER_GUARD,
            app_home=app_home,
            prepare_result=prepare_result,
            prepared_challenge=prepared_challenge,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
            memory_owner=memory_owner,
        )
    del app_home, prepare_result, prepared_challenge
    del binding, authority_scope, computer_policy, computer_limits, memory_owner
    if owner is None:
        raise TypeError(_CHALLENGE_UNAVAILABLE) from None
    return owner


def _bind_prepared_local_http_response_construction_registration(
    source: object,
    *,
    registration: object,
) -> bool:
    try:
        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(registration) is not _InitialChallengeRegistrationCustody
            or not _challenge_owner_context_is_current(source)
            or get_ident() != registration._owner_thread_id
        ):
            return False
        with registration._lock:
            registration_state = registration._state
        with source._lock:
            if not _challenge_owner_context_is_current(source):
                return False
            if source._state == "new":
                if registration_state != "ready":
                    return False
                source._registration_source = registration
                source._state = "registration_bound"
                return True
            return source._registration_source is registration and source._state in {
                "registration_bound",
                "preparation_claiming",
                "prepared_deposited",
                "ready",
            }
    except BaseException:
        return False


def _deposit_prepared_local_http_response_construction_registration(
    source: object,
    **values: object,
) -> bool:
    try:
        registration = values["registration"]
        prepare_result = values["prepare_result"]
        prepared_challenge = values["prepared_challenge"]
        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(registration) is not _InitialChallengeRegistrationCustody
            or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or prepare_result.plan.payload["command_origin"] != LOCAL_HTTP_COMMAND_ORIGIN
            or not _challenge_owner_context_is_current(source)
            or get_ident() != registration._owner_thread_id
            or not _exact_prepared_owner_inputs(**values)
        ):
            return False
        with registration._lock:
            if (
                registration._state != "registering"
                or registration._app_home != values["app_home"]
                or registration._prepare_result is not prepare_result
                or registration._binding is not values["binding"]
                or registration._authority_scope is not values["authority_scope"]
                or registration._computer_policy is not values["computer_policy"]
                or registration._computer_limits is not values["computer_limits"]
                or registration._currentness is not prepared_challenge.live_currentness
                or registration._memory_owner is not values["memory_owner"]
            ):
                return False
        currentness = prepared_challenge.live_currentness
        with currentness._lock:
            with source._lock:
                if not _challenge_owner_context_is_current(source):
                    return False
                if source._registration_source is not registration:
                    return False
                if source._state in {"prepared_deposited", "ready"}:
                    return _same_prepared_local_http_source(source, values=values)
                if source._state not in {"registration_bound", "preparation_claiming"}:
                    return False
                resuming = source._state == "preparation_claiming"
                if not resuming and currentness._prepared_owner_claimed is not False:
                    return False
                if not resuming:
                    _retain_prepared_local_http_source(source, values=values)
                    source._state = "preparation_claiming"
            marker = currentness._prepared_owner_claimed
            if marker is False:
                claimed = _claim_exact_prepared_owner_inputs(**values)
            else:
                claimed = resuming and marker == "prepared"
            if not claimed:
                return False
            with source._lock:
                if (
                    source._state != "preparation_claiming"
                    or source._registration_source is not registration
                    or not _same_prepared_local_http_source(source, values=values)
                ):
                    return False
                source._state = "prepared_deposited"
                return True
    except BaseException:
        return False


def _publish_prepared_local_http_response_construction_registration(
    source: object,
    *,
    registration: object,
) -> bool:
    try:
        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(registration) is not _InitialChallengeRegistrationCustody
            or not _challenge_owner_context_is_current(source)
        ):
            return False
        with registration._lock:
            if registration._state != "transferred":
                return False
        with source._lock:
            if not _challenge_owner_context_is_current(source):
                return False
            if source._registration_source is not registration:
                return False
            if source._state == "ready":
                return True
            if source._state != "prepared_deposited":
                return False
            source._state = "ready"
            return True
    except BaseException:
        return False


def _retain_prepared_local_http_source(source: object, *, values: dict[str, object]) -> None:
    source._app_home = values["app_home"]  # type: ignore[attr-defined]
    source._prepare_result = values["prepare_result"]  # type: ignore[attr-defined]
    source._prepared_challenge = values["prepared_challenge"]  # type: ignore[attr-defined]
    source._binding = values["binding"]  # type: ignore[attr-defined]
    source._authority_scope = values["authority_scope"]  # type: ignore[attr-defined]
    source._computer_policy = values["computer_policy"]  # type: ignore[attr-defined]
    source._computer_limits = values["computer_limits"]  # type: ignore[attr-defined]
    source._memory_owner = values["memory_owner"]  # type: ignore[attr-defined]


def _same_prepared_local_http_source(source: object, *, values: dict[str, object]) -> bool:
    return (
        source._app_home == values["app_home"]  # type: ignore[attr-defined]
        and source._prepare_result is values["prepare_result"]  # type: ignore[attr-defined]
        and source._prepared_challenge is values["prepared_challenge"]  # type: ignore[attr-defined]
        and source._binding is values["binding"]  # type: ignore[attr-defined]
        and source._authority_scope is values["authority_scope"]  # type: ignore[attr-defined]
        and source._computer_policy is values["computer_policy"]  # type: ignore[attr-defined]
        and source._computer_limits is values["computer_limits"]  # type: ignore[attr-defined]
        and source._memory_owner is values["memory_owner"]  # type: ignore[attr-defined]
    )


def _open_approved_sequential_response_construction_initial_challenge() -> (
    ApprovedSequentialRunResponseConstructionInitialChallenge
):
    return ApprovedSequentialRunResponseConstructionInitialChallenge(
        _guard=_APPROVED_OWNER_GUARD,
    )


def _open_prepared_local_http_sequential_response_construction_run() -> (
    PreparedLocalHttpSequentialResponseConstructionRun
):
    return PreparedLocalHttpSequentialResponseConstructionRun(
        _guard=_PREPARED_HTTP_OWNER_GUARD,
    )


def _valid_prepared_owner_inputs(**values: object) -> bool:
    try:
        if values["_guard"] is not _PREPARED_OWNER_GUARD:
            return False
        return _claim_exact_prepared_owner_inputs(**values)
    except Exception:
        return False


def _claim_exact_prepared_owner_inputs(**values: object) -> bool:
    try:
        if not _exact_prepared_owner_inputs(**values):
            return False
        prepared = values["prepared_challenge"]
        currentness = prepared.live_currentness  # type: ignore[attr-defined]
        return currentness._claim_for_prepared_owner(
            app_home=values["app_home"],
            prepare_result=values["prepare_result"],
            binding=values["binding"],
            authority_scope=values["authority_scope"],
            computer_policy=values["computer_policy"],
            computer_limits=values["computer_limits"],
        )
    except Exception:
        return False


def _exact_prepared_owner_inputs(**values: object) -> bool:
    try:
        prepared = values["prepared_challenge"]
        if type(prepared) is not PreparedSequentialRunResponseConstructionInitialChallenge:
            return False
        currentness = prepared.live_currentness
        return (
            isinstance(values["app_home"], Path)
            and type(values["prepare_result"]) is SequentialRunResponseConstructionPrepareResult
            and prepared.state
            is SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
            and type(prepared.challenge) is SequentialRunResponseConstructionSupervisedChallenge
            and prepared.challenge.state is SequentialRunSupervisedChallengeState.PREPARED
            and type(prepared.token_custody)
            is SequentialRunResponseConstructionChallengeTokenCustody
            and type(currentness) is SequentialRunResponseConstructionInitialCurrentnessCustody
            and type(values["binding"]) is SequentialAgentRunBinding
            and type(values["authority_scope"]) is SequentialAgentRunAuthorityScope
            and type(values["computer_policy"]) is SequentialRunComputerPolicy
            and type(values["computer_limits"]) is SequentialRunComputerLimits
            and prepared.memory_owner is values["memory_owner"]
            and _require_exact_initial_memory_owner(
                binding=values["binding"],
                authority_scope=values["authority_scope"],
                prepare_result=values["prepare_result"],
                memory_owner=values["memory_owner"],
            )
            is values["memory_owner"]
        )
    except Exception:
        return False


__all__: tuple[str, ...] = ()
