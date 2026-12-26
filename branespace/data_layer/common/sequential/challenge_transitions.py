"""Structural checks for a durable sequential Run challenge transition."""

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunDurableSupervisedChallenge,
)

MUTABLE_COLUMNS = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "job_id",
    "run_id",
    "delegation_id",
    "invalidation_code",
)


def challenge_transition_error(
    expected: SequentialRunDurableSupervisedChallenge,
    replacement: SequentialRunDurableSupervisedChallenge,
    *,
    mutable_columns: tuple[str, ...],
    states: type[SequentialRunSupervisedChallengeState],
) -> str | None:
    # The adapter supplies the same columns and state enum it uses for its native writes.
    if type(expected) is not type(replacement):
        return "initial Run challenge transition changed contract family."
    immutable_fields = tuple(
        field_name for field_name in expected.payload if field_name not in mutable_columns
    )
    if any(
        expected.payload[field_name] != replacement.payload[field_name]
        for field_name in immutable_fields
    ):
        return "initial Run challenge transition changed immutable fields."
    allowed = {
        states.PREPARED: {states.APPROVED, states.EXPIRED, states.INVALIDATED},
        states.APPROVED: {states.CONSUMED, states.EXPIRED, states.INVALIDATED},
    }
    if replacement.state not in allowed.get(expected.state, set()):
        return "initial Run challenge transition is not admitted."
    return None
