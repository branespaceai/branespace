"""Process-local one-use token custody for ADR-125 v2 Run approval."""

from __future__ import annotations

from threading import Lock, get_ident
from typing import final

from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    _require_state,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeToken,
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallengeState,
    _require_exact_type,
)

__all__ = (
    "SequentialRunResponseConstructionChallengeTokenCustody",
    "SequentialRunResponseConstructionConsumedChallengeClaim",
)


@final
class SequentialRunResponseConstructionConsumedChallengeClaim:
    """One process-local transfer of the exact v2 ceremony to a live Run."""

    __slots__ = ("_challenge", "_prepare_result")
    __hash__ = None

    def __init__(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
    ) -> None:
        if type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge or (
            challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        ):
            raise SequentialRunChallengeValidationError(
                "consumed response-construction claim requires an exact consumed v2 challenge."
            )
        validate_sequential_run_response_construction_challenge_prepare_result(
            challenge,
            prepare_result=prepare_result,
        )
        object.__setattr__(self, "_challenge", challenge)
        object.__setattr__(self, "_prepare_result", prepare_result)

    def __setattr__(self, name: str, value: object) -> None:
        del name, value
        raise AttributeError(
            "SequentialRunResponseConstructionConsumedChallengeClaim is immutable."
        )

    @property
    def challenge(self) -> SequentialRunResponseConstructionSupervisedChallenge:
        return self._challenge

    @property
    def prepare_result(self) -> SequentialRunResponseConstructionPrepareResult:
        return self._prepare_result

    @property
    def challenge_token(self) -> SequentialRunChallengeToken:
        return self._prepare_result.challenge_packet.challenge_token

    @property
    def challenge_token_transport_value(self) -> str:
        """Return the token only for token-keyed live-session commitments."""

        return self.challenge_token.to_transport_value()

    def __repr__(self) -> str:
        return "<SequentialRunResponseConstructionConsumedChallengeClaim token=redacted>"

    def __reduce__(self) -> object:
        raise TypeError(
            "SequentialRunResponseConstructionConsumedChallengeClaim cannot be pickled."
        )

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError(
            "SequentialRunResponseConstructionConsumedChallengeClaim cannot be pickled."
        )

    def __getstate__(self) -> object:
        raise TypeError(
            "SequentialRunResponseConstructionConsumedChallengeClaim cannot be serialized."
        )


@final
class SequentialRunResponseConstructionChallengeTokenCustody:
    """Transient exact-v2 custody that releases packet and token once.

    Composition creates this beside the prepared v2 durable row and retains it
    through approval on the creating coordinator thread. Only that thread and
    a correlated consumed v2 row may claim the material for a live Run.
    """

    __slots__ = (
        "_claimed",
        "_lock",
        "_prepare_result",
        "_prepared_challenge",
        "_thread_id",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        prepared_challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> None:
        _require_exact_type(
            "prepare_result",
            prepare_result,
            SequentialRunResponseConstructionPrepareResult,
        )
        exact_prepared = _require_state(
            prepared_challenge,
            SequentialRunSupervisedChallengeState.PREPARED,
        )
        validate_sequential_run_response_construction_challenge_prepare_result(
            exact_prepared,
            prepare_result=prepare_result,
        )
        object.__setattr__(self, "_prepare_result", prepare_result)
        object.__setattr__(self, "_prepared_challenge", exact_prepared)
        object.__setattr__(self, "_claimed", False)
        object.__setattr__(self, "_lock", Lock())
        object.__setattr__(self, "_thread_id", get_ident())

    def __setattr__(self, name: str, value: object) -> None:
        del name, value
        raise AttributeError("SequentialRunResponseConstructionChallengeTokenCustody is immutable.")

    @property
    def challenge_id(self) -> str:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "v2 challenge material has already transferred to a live Run."
                )
            return self._prepared_challenge.challenge_id

    @property
    def prepare_result(self) -> SequentialRunResponseConstructionPrepareResult:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "v2 challenge material has already transferred to a live Run."
                )
            return self._prepare_result

    @property
    def claimed(self) -> bool:
        self._require_thread()
        with self._lock:
            return self._claimed

    def validate_snapshot(
        self,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> None:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "v2 challenge material has already transferred to a live Run."
                )
            validate_sequential_run_response_construction_challenge_prepare_result(
                challenge,
                prepare_result=self._prepare_result,
            )

    def claim_consumed(
        self,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> SequentialRunResponseConstructionConsumedChallengeClaim:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "v2 challenge token custody has already been claimed."
                )
            claim = SequentialRunResponseConstructionConsumedChallengeClaim(
                challenge=challenge,
                prepare_result=self._prepare_result,
            )
            object.__setattr__(self, "_prepare_result", None)
            object.__setattr__(self, "_prepared_challenge", None)
            object.__setattr__(self, "_claimed", True)
            return claim

    def __repr__(self) -> str:
        with self._lock:
            return (
                "<SequentialRunResponseConstructionChallengeTokenCustody claimed>"
                if self._claimed
                else ("<SequentialRunResponseConstructionChallengeTokenCustody token=redacted>")
            )

    def __reduce__(self) -> object:
        raise TypeError("SequentialRunResponseConstructionChallengeTokenCustody cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("SequentialRunResponseConstructionChallengeTokenCustody cannot be pickled.")

    def __getstate__(self) -> object:
        raise TypeError(
            "SequentialRunResponseConstructionChallengeTokenCustody cannot be serialized."
        )

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError(
                "sequential Run response-construction challenge token custody belongs to "
                "another thread."
            )
