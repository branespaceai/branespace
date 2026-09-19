"""Public, content-safe results for local CLI sequential Run preparation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import Lock, get_ident
from typing import NoReturn

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterSessionBinding,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)

from .challenge import (
    PreparedSequentialRunInitialChallenge,
    SequentialRunInitialChallengePreparationState,
)

__all__ = (
    "LocalHttpSequentialRunPreparationReason",
    "LocalHttpSequentialRunPreparationResult",
    "LocalCliSequentialRunPreparationReason",
    "LocalCliSequentialRunPreparationResult",
    "PreparedLocalHttpSequentialRun",
    "PreparedLocalCliSequentialRun",
)

_PREPARED_OWNER_GUARD = object()
_PREPARED_OWNER_UNAVAILABLE = "prepared local CLI sequential Run is unavailable."
_PREPARED_HTTP_OWNER_GUARD = object()
_PREPARED_HTTP_OWNER_UNAVAILABLE = "prepared local HTTP sequential Run is unavailable."


class LocalCliSequentialRunPreparationReason(StrEnum):
    """Closed, sanitized reasons for the public preparation boundary."""

    PREPARED = "sequential_run_prepared"
    RESOURCE_QUARANTINED = "computer_resource_quarantined"
    APPROVED_EXISTS = "approved_challenge_exists"
    ACTIVE_LIMIT_REACHED = "active_challenge_limit_reached"
    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH = (
        "memory_active_generation_vector_space_mismatch"
    )
    UNAVAILABLE = "sequential_run_unavailable"
    OUTCOME_UNKNOWN = "sequential_run_preparation_outcome_unknown"


class LocalHttpSequentialRunPreparationReason(StrEnum):
    """Closed, sanitized reasons for the HTTP preparation boundary."""

    PREPARED = "sequential_run_prepared"
    RESOURCE_QUARANTINED = "computer_resource_quarantined"
    APPROVED_EXISTS = "approved_challenge_exists"
    ACTIVE_LIMIT_REACHED = "active_challenge_limit_reached"
    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH = (
        "memory_active_generation_vector_space_mismatch"
    )
    UNAVAILABLE = "sequential_run_unavailable"
    OUTCOME_UNKNOWN = "sequential_run_preparation_outcome_unknown"


_REASON_BY_STATE = {
    SequentialRunInitialChallengePreparationState.PREPARED: (
        LocalCliSequentialRunPreparationReason.PREPARED
    ),
    SequentialRunInitialChallengePreparationState.RESOURCE_QUARANTINED: (
        LocalCliSequentialRunPreparationReason.RESOURCE_QUARANTINED
    ),
    SequentialRunInitialChallengePreparationState.APPROVED_EXISTS: (
        LocalCliSequentialRunPreparationReason.APPROVED_EXISTS
    ),
    SequentialRunInitialChallengePreparationState.ACTIVE_LIMIT_REACHED: (
        LocalCliSequentialRunPreparationReason.ACTIVE_LIMIT_REACHED
    ),
    SequentialRunInitialChallengePreparationState.UNAVAILABLE: (
        LocalCliSequentialRunPreparationReason.UNAVAILABLE
    ),
    SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN: (
        LocalCliSequentialRunPreparationReason.OUTCOME_UNKNOWN
    ),
}

_HTTP_REASON_BY_STATE = {
    state: LocalHttpSequentialRunPreparationReason(reason.value)
    for state, reason in _REASON_BY_STATE.items()
}

_ALLOWED_REASON_VALUES_BY_STATE = {
    state: frozenset({reason.value}) for state, reason in _REASON_BY_STATE.items()
}
_ALLOWED_REASON_VALUES_BY_STATE[SequentialRunInitialChallengePreparationState.UNAVAILABLE] = (
    frozenset(
        {
            LocalCliSequentialRunPreparationReason.UNAVAILABLE.value,
            LocalCliSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH.value,
        }
    )
)


class PreparedLocalCliSequentialRun:
    """One-use, thread-affine custody for an exact prepared local CLI Run.

    This owner deliberately has no transport serializer.  Only its closed
    ``prepare_result`` packet is suitable for trusted presentation.
    """

    __slots__ = (
        "__app_home",
        "__binding",
        "__claimed",
        "__computer_limits",
        "__computer_policy",
        "__lock",
        "__owner_thread_id",
        "__prepare_result",
        "__prepared_challenge",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        prepare_result: SequentialRunPrepareResult,
        prepared_challenge: PreparedSequentialRunInitialChallenge,
        binding: SequentialAgentRunBinding,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
    ) -> None:
        if (
            _guard is not _PREPARED_OWNER_GUARD
            or not isinstance(app_home, Path)
            or type(prepare_result) is not SequentialRunPrepareResult
            or type(prepared_challenge) is not PreparedSequentialRunInitialChallenge
            or prepared_challenge.state
            is not SequentialRunInitialChallengePreparationState.PREPARED
            or prepared_challenge.live_currentness is None
            or prepared_challenge.token_custody is None
            or prepared_challenge.challenge is None
            or prepared_challenge.live_currentness.prepare_result is not prepare_result
            or type(binding) is not SequentialAgentRunBinding
            or type(computer_policy) is not SequentialRunComputerPolicy
            or type(computer_limits) is not SequentialRunComputerLimits
        ):
            raise TypeError(_PREPARED_OWNER_UNAVAILABLE)
        self.__app_home = app_home
        self.__prepare_result = prepare_result
        self.__prepared_challenge = prepared_challenge
        self.__binding = binding
        self.__computer_policy = computer_policy
        self.__computer_limits = computer_limits
        self.__owner_thread_id = get_ident()
        self.__lock = Lock()
        self.__claimed = False

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        """Return the exact closed packet intended for trusted presentation."""

        self.__require_owner_thread()
        return self.__prepare_result

    def _claim_for_presentation(
        self,
    ) -> tuple[
        Path,
        PreparedSequentialRunInitialChallenge,
        SequentialAgentRunBinding,
        SequentialRunComputerPolicy,
        SequentialRunComputerLimits,
    ]:
        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed:
                raise RuntimeError(_PREPARED_OWNER_UNAVAILABLE)
            self.__claimed = True
            return (
                self.__app_home,
                self.__prepared_challenge,
                self.__binding,
                self.__computer_policy,
                self.__computer_limits,
            )

    def __require_owner_thread(self) -> None:
        if get_ident() != self.__owner_thread_id:
            raise RuntimeError(_PREPARED_OWNER_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_PREPARED_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PREPARED_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PREPARED_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PREPARED_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<prepared local CLI sequential Run token=redacted>"


class PreparedLocalHttpSequentialRun:
    """One-use, thread-affine live custody for an HTTP-prepared challenge."""

    __slots__ = (
        "__app_home",
        "__binding",
        "__claimed",
        "__computer_limits",
        "__computer_policy",
        "__lock",
        "__owner_thread_id",
        "__prepare_result",
        "__prepared_challenge",
        "__presenter_registry",
        "__presenter_session",
        "__shell_origin",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        prepare_result: SequentialRunPrepareResult,
        prepared_challenge: PreparedSequentialRunInitialChallenge,
        binding: SequentialAgentRunBinding,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
        presenter_registry: InMemoryWebShellPresenterRegistry | None,
        presenter_session: WebShellPresenterSessionBinding | None,
        shell_origin: str | None,
    ) -> None:
        plan = prepare_result.plan.payload
        web_presented = plan["presenter_session_id"] is not None
        if (
            _guard is not _PREPARED_HTTP_OWNER_GUARD
            or not isinstance(app_home, Path)
            or type(prepare_result) is not SequentialRunPrepareResult
            or plan["command_origin"] != "local.http"
            or type(prepared_challenge) is not PreparedSequentialRunInitialChallenge
            or prepared_challenge.state
            is not SequentialRunInitialChallengePreparationState.PREPARED
            or prepared_challenge.live_currentness is None
            or prepared_challenge.token_custody is None
            or prepared_challenge.challenge is None
            or prepared_challenge.live_currentness.prepare_result is not prepare_result
            or type(binding) is not SequentialAgentRunBinding
            or type(computer_policy) is not SequentialRunComputerPolicy
            or type(computer_limits) is not SequentialRunComputerLimits
            or (
                web_presented
                and (
                    type(presenter_registry) is not InMemoryWebShellPresenterRegistry
                    or type(presenter_session) is not WebShellPresenterSessionBinding
                    or type(shell_origin) is not str
                    or presenter_session.presenter_session_id != plan["presenter_session_id"]
                )
            )
            or (
                not web_presented
                and (
                    presenter_registry is not None
                    or presenter_session is not None
                    or shell_origin is not None
                )
            )
        ):
            raise TypeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)
        self.__app_home = app_home
        self.__prepare_result = prepare_result
        self.__prepared_challenge = prepared_challenge
        self.__binding = binding
        self.__computer_policy = computer_policy
        self.__computer_limits = computer_limits
        self.__presenter_registry = presenter_registry
        self.__presenter_session = presenter_session
        self.__shell_origin = shell_origin
        self.__owner_thread_id = get_ident()
        self.__lock = Lock()
        self.__claimed = "ready"

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        self.__require_owner_thread()
        return self.__prepare_result

    def _approval_inputs(
        self,
    ) -> tuple[
        Path,
        PreparedSequentialRunInitialChallenge,
        SequentialAgentRunBinding,
        SequentialRunComputerPolicy,
        SequentialRunComputerLimits,
        InMemoryWebShellPresenterRegistry | None,
        WebShellPresenterSessionBinding | None,
        str | None,
    ]:
        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed != "ready":
                raise RuntimeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)
            return (
                self.__app_home,
                self.__prepared_challenge,
                self.__binding,
                self.__computer_policy,
                self.__computer_limits,
                self.__presenter_registry,
                self.__presenter_session,
                self.__shell_origin,
            )

    def _claim_for_start(
        self,
    ) -> tuple[
        Path,
        PreparedSequentialRunInitialChallenge,
        SequentialAgentRunBinding,
        SequentialRunComputerPolicy,
        SequentialRunComputerLimits,
    ]:
        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed != "ready":
                raise RuntimeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)
            self.__claimed = "starting"
            return (
                self.__app_home,
                self.__prepared_challenge,
                self.__binding,
                self.__computer_policy,
                self.__computer_limits,
            )

    def _fence_initial_approval_outcome_unknown(self) -> None:
        """Prevent any retry or start after an uncertain approval mutation."""

        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed == "approval_outcome_unknown":
                return
            if self.__claimed != "ready":
                raise RuntimeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)
            self.__claimed = "approval_outcome_unknown"

    def _claim_for_abandon(
        self,
    ) -> tuple[Path, PreparedSequentialRunInitialChallenge] | None:
        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed in {"starting", "closed"}:
                return None
            self.__claimed = "abandoning"
            return self.__app_home, self.__prepared_challenge

    def _complete_abandon(self) -> None:
        with self.__lock:
            self.__require_owner_thread()
            if self.__claimed == "closed":
                return
            if self.__claimed != "abandoning":
                raise RuntimeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)
            self.__claimed = "closed"

    def __require_owner_thread(self) -> None:
        if get_ident() != self.__owner_thread_id:
            raise RuntimeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PREPARED_HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<prepared local HTTP sequential Run token=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class LocalCliSequentialRunPreparationResult:
    """Closed result; refused preparations never expose live or token custody."""

    state: SequentialRunInitialChallengePreparationState
    reason: LocalCliSequentialRunPreparationReason
    prepared: PreparedLocalCliSequentialRun | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.reason) is not LocalCliSequentialRunPreparationReason
            or not _preparation_reason_is_allowed(self.state, self.reason)
            or (
                self.state is SequentialRunInitialChallengePreparationState.PREPARED
                and type(self.prepared) is not PreparedLocalCliSequentialRun
            )
            or (
                self.state is not SequentialRunInitialChallengePreparationState.PREPARED
                and self.prepared is not None
            )
        ):
            raise ValueError("local CLI sequential Run preparation result is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class LocalHttpSequentialRunPreparationResult:
    """Closed HTTP result; only success exposes owner-thread custody."""

    state: SequentialRunInitialChallengePreparationState
    reason: LocalHttpSequentialRunPreparationReason
    prepared: PreparedLocalHttpSequentialRun | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.reason) is not LocalHttpSequentialRunPreparationReason
            or not _preparation_reason_is_allowed(self.state, self.reason)
            or (
                self.state is SequentialRunInitialChallengePreparationState.PREPARED
                and type(self.prepared) is not PreparedLocalHttpSequentialRun
            )
            or (
                self.state is not SequentialRunInitialChallengePreparationState.PREPARED
                and self.prepared is not None
            )
        ):
            raise ValueError("local HTTP sequential Run preparation result is invalid.")


def _preparation_reason_is_allowed(
    state: SequentialRunInitialChallengePreparationState,
    reason: LocalCliSequentialRunPreparationReason | LocalHttpSequentialRunPreparationReason,
) -> bool:
    if type(state) is not SequentialRunInitialChallengePreparationState:
        return False
    if type(reason) not in {
        LocalCliSequentialRunPreparationReason,
        LocalHttpSequentialRunPreparationReason,
    }:
        return False
    allowed = _ALLOWED_REASON_VALUES_BY_STATE.get(state)
    return allowed is not None and reason.value in allowed


def _preparation_reason(
    state: SequentialRunInitialChallengePreparationState,
) -> LocalCliSequentialRunPreparationReason:
    try:
        return _REASON_BY_STATE[state]
    except KeyError, TypeError:
        raise ValueError("local CLI sequential Run preparation state is invalid.") from None


def _mint_prepared_local_cli_sequential_run(
    *,
    app_home: Path,
    prepare_result: SequentialRunPrepareResult,
    prepared_challenge: PreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
) -> PreparedLocalCliSequentialRun:
    return PreparedLocalCliSequentialRun(
        _guard=_PREPARED_OWNER_GUARD,
        app_home=app_home,
        prepare_result=prepare_result,
        prepared_challenge=prepared_challenge,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
    )


def _http_preparation_reason(
    state: SequentialRunInitialChallengePreparationState,
) -> LocalHttpSequentialRunPreparationReason:
    try:
        return _HTTP_REASON_BY_STATE[state]
    except KeyError, TypeError:
        raise ValueError("local HTTP sequential Run preparation state is invalid.") from None


def _mint_prepared_local_http_sequential_run(
    *,
    app_home: Path,
    prepare_result: SequentialRunPrepareResult,
    prepared_challenge: PreparedSequentialRunInitialChallenge,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    presenter_registry: InMemoryWebShellPresenterRegistry | None,
    presenter_session: WebShellPresenterSessionBinding | None,
    shell_origin: str | None,
) -> PreparedLocalHttpSequentialRun:
    return PreparedLocalHttpSequentialRun(
        _guard=_PREPARED_HTTP_OWNER_GUARD,
        app_home=app_home,
        prepare_result=prepare_result,
        prepared_challenge=prepared_challenge,
        binding=binding,
        computer_policy=computer_policy,
        computer_limits=computer_limits,
        presenter_registry=presenter_registry,
        presenter_session=presenter_session,
        shell_origin=shell_origin,
    )
