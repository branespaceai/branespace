"""Persistence port for ADR-123/v2 ADR-125 sequential Run challenges."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES = 256

type SequentialRunDurableSupervisedChallenge = (
    SequentialRunSupervisedChallenge | SequentialRunResponseConstructionSupervisedChallenge
)


class SequentialRunChallengePersistenceError(RuntimeError):
    """Durable initial Run challenge state cannot be trusted."""


class SequentialRunChallengeCompareAndSetError(SequentialRunChallengePersistenceError):
    """An expected initial Run challenge snapshot is no longer current."""


class SequentialRunChallengePreparationState(StrEnum):
    PREPARED = "prepared"
    RESOURCE_QUARANTINED = "resource_quarantined"
    APPROVED_EXISTS = "approved_exists"
    ACTIVE_LIMIT_REACHED = "active_limit_reached"


@dataclass(frozen=True, slots=True)
class SequentialRunChallengePreparationResult:
    state: SequentialRunChallengePreparationState
    challenge: SequentialRunDurableSupervisedChallenge | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunChallengePreparationState:
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge preparation state is invalid."
            )
        if self.state is SequentialRunChallengePreparationState.PREPARED:
            if type(self.challenge) not in {
                SequentialRunSupervisedChallenge,
                SequentialRunResponseConstructionSupervisedChallenge,
            }:
                raise SequentialRunChallengePersistenceError(
                    "prepared initial Run challenge result requires one challenge."
                )
        elif self.challenge is not None:
            raise SequentialRunChallengePersistenceError(
                "denied initial Run challenge preparation cannot expose a challenge."
            )


class SequentialRunChallengeStore(Protocol):
    """Content-free durable state for the ADR-123/v2 ADR-125 consent ceremony.

    This port deliberately cannot accept a challenge token, prepare request,
    displayed plan, cwd, predicate, goal, provider callback, or worker handle.
    Every write participates in an outer transaction.
    """

    def active_identity_for_tuple(
        self, *, authority_scope: str, physical_resource_lock_id: str
    ) -> tuple[str, str] | None:
        """Read the sole active direct/sequential identity, rejecting ambiguity.

        The caller owns a coherent snapshot. This reflects the shared tuple
        exclusion used by prepare; it grants no live custody or effect authority.
        """
        ...

    def prepare(
        self,
        *,
        scope: TransactionScope,
        challenge: SequentialRunDurableSupervisedChallenge,
        now: str,
    ) -> SequentialRunChallengePreparationResult: ...

    def get(
        self,
        challenge_id: str,
    ) -> SequentialRunDurableSupervisedChallenge | None: ...

    def access(
        self,
        *,
        scope: TransactionScope,
        challenge_id: str,
        now: str,
    ) -> SequentialRunDurableSupervisedChallenge | None: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialRunDurableSupervisedChallenge,
        replacement: SequentialRunDurableSupervisedChallenge,
    ) -> SequentialRunDurableSupervisedChallenge: ...
