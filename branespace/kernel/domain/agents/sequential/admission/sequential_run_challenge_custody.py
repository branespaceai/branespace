"""Process-local one-use token custody for ADR-123 sequential Run approval."""

from __future__ import annotations

from threading import Lock, get_ident
from typing import final

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    SequentialRunPrepareResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeToken,
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallengeState,
    _require_exact_type,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunSupervisedChallenge,
    _require_state,
    validate_sequential_run_challenge_prepare_result,
)

__all__ = (
    "SequentialRunChallengeTokenCustody",
    "SequentialRunConsumedChallengeClaim",
)


@final
class SequentialRunConsumedChallengeClaim:
    """One process-local transfer of the packet, plan, and token to a live Run."""

    __slots__ = ("_challenge", "_prepare_result")
    __hash__ = None

    def __init__(
        self,
        *,
        challenge: SequentialRunSupervisedChallenge,
        prepare_result: SequentialRunPrepareResult,
    ) -> None:
        if type(challenge) is not SequentialRunSupervisedChallenge or (
            challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        ):
            raise SequentialRunChallengeValidationError(
                "consumed claim requires an exact consumed challenge."
            )
        validate_sequential_run_challenge_prepare_result(
            challenge,
            prepare_result=prepare_result,
        )
        object.__setattr__(self, "_challenge", challenge)
        object.__setattr__(self, "_prepare_result", prepare_result)

    def __setattr__(self, name: str, value: object) -> None:
        del name, value
        raise AttributeError("SequentialRunConsumedChallengeClaim is immutable.")

    @property
    def challenge(self) -> SequentialRunSupervisedChallenge:
        return self._challenge

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        return self._prepare_result

    @property
    def challenge_token(self) -> SequentialRunChallengeToken:
        return self._prepare_result.challenge_packet.challenge_token

    @property
    def challenge_token_transport_value(self) -> str:
        """Return the token only for token-keyed live-session commitments."""

        return self.challenge_token.to_transport_value()

    def __repr__(self) -> str:
        return "<SequentialRunConsumedChallengeClaim token=redacted>"

    def __reduce__(self) -> object:
        raise TypeError("SequentialRunConsumedChallengeClaim cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("SequentialRunConsumedChallengeClaim cannot be pickled.")

    def __getstate__(self) -> object:
        raise TypeError("SequentialRunConsumedChallengeClaim cannot be serialized.")


@final
class SequentialRunChallengeTokenCustody:
    """Transient custody that releases its packet and token exactly once.

    Composition creates this beside the prepared durable row and retains it
    through approval on the creating coordinator thread.  Only that thread and
    a correlated consumed row (normally the strict CAS readback) can claim the
    material for a live Run session.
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
        prepare_result: SequentialRunPrepareResult,
        prepared_challenge: SequentialRunSupervisedChallenge,
    ) -> None:
        _require_exact_type("prepare_result", prepare_result, SequentialRunPrepareResult)
        exact_prepared = _require_state(
            prepared_challenge,
            SequentialRunSupervisedChallengeState.PREPARED,
        )
        validate_sequential_run_challenge_prepare_result(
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
        raise AttributeError("SequentialRunChallengeTokenCustody is immutable.")

    @property
    def challenge_id(self) -> str:
        self._require_thread()
        with self._lock:
            return self._prepared_challenge.challenge_id

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "challenge material has already transferred to a live Run."
                )
            return self._prepare_result

    @property
    def claimed(self) -> bool:
        self._require_thread()
        with self._lock:
            return self._claimed

    def validate_snapshot(self, challenge: SequentialRunSupervisedChallenge) -> None:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "challenge material has already transferred to a live Run."
                )
            validate_sequential_run_challenge_prepare_result(
                challenge,
                prepare_result=self._prepare_result,
            )

    def claim_consumed(
        self,
        challenge: SequentialRunSupervisedChallenge,
    ) -> SequentialRunConsumedChallengeClaim:
        self._require_thread()
        with self._lock:
            if self._claimed:
                raise SequentialRunChallengeValidationError(
                    "challenge token custody has already been claimed."
                )
            claim = SequentialRunConsumedChallengeClaim(
                challenge=challenge,
                prepare_result=self._prepare_result,
            )
            object.__setattr__(self, "_claimed", True)
            return claim

    def __repr__(self) -> str:
        with self._lock:
            return (
                "<SequentialRunChallengeTokenCustody claimed>"
                if self._claimed
                else "<SequentialRunChallengeTokenCustody token=redacted>"
            )

    def __reduce__(self) -> object:
        raise TypeError("SequentialRunChallengeTokenCustody cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("SequentialRunChallengeTokenCustody cannot be pickled.")

    def __getstate__(self) -> object:
        raise TypeError("SequentialRunChallengeTokenCustody cannot be serialized.")

    def _require_thread(self) -> None:
        if get_ident() != self._thread_id:
            raise RuntimeError("sequential Run challenge token custody belongs to another thread.")
