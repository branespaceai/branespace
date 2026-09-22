"""Computer-delegation ceilings, independent of engine strategy and request defaults."""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta

CAPABILITY_NAME = "computer.execute"
AUTHORITY_PROFILE_ID = "computer.execute.policy.run_delegated.v1"
# The JSON/Web representation must preserve every integer exactly. This is not
# an operational budget; the current user-configured policy supplies that limit.
MAX_EXACT_INTEGER = 2**53 - 1
DEFAULT_COMPUTER_ALLOWANCE = 16
DEFAULT_DELEGATION_LIFETIME_SECONDS = 1800


def is_computer_delegation_policy_coordinate(*, scope_type: str, scope_id: str, key: str) -> bool:
    return (scope_type, scope_id, key) == ("capability_policy", CAPABILITY_NAME, "run_delegated.v1")


class ComputerDelegationPolicyDenied(ValueError):
    """The requested immutable authority envelope exceeds current policy."""


class ComputerDelegationPolicyRevisionConflict(ValueError):
    """The canonical policy changed before replacement."""


@dataclass(frozen=True, slots=True)
class ComputerDelegationPolicy:
    maximum_computer_allowance: int = field(
        default=DEFAULT_COMPUTER_ALLOWANCE,
        metadata={
            "type": "integer",
            "title": "Computer actions permitted",
            "description": "Maximum computer actions allowed by one delegated authority envelope.",
            "minimum": 1,
        },
    )
    maximum_delegation_lifetime_seconds: int = field(
        default=DEFAULT_DELEGATION_LIFETIME_SECONDS,
        metadata={
            "type": "integer",
            "title": "Delegation validity (seconds)",
            "description": (
                "Maximum time a delegated computer authority envelope remains valid; "
                "this does not limit engine execution time."
            ),
            "minimum": 1,
        },
    )

    def __post_init__(self):
        for definition in fields(self):
            value = getattr(self, definition.name)
            if type(value) is not int or not (
                definition.metadata["minimum"] <= value <= MAX_EXACT_INTEGER
            ):
                raise ValueError("computer_delegation_policy_invalid")

    def value(self) -> dict[str, int]:
        return {definition.name: getattr(self, definition.name) for definition in fields(self)}

    def require_permits(self, *, computer_allowance, delegation_lifetime_seconds) -> None:
        for value, ceiling in (
            (computer_allowance, self.maximum_computer_allowance),
            (delegation_lifetime_seconds, self.maximum_delegation_lifetime_seconds),
        ):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ComputerDelegationPolicyDenied("computer_delegation_policy_exceeded")


@dataclass(frozen=True, slots=True)
class ComputerDelegationPolicySnapshot:
    revision: int | None
    policy: ComputerDelegationPolicy

    def __post_init__(self):
        validate_policy_revision(self.revision)
        if type(self.policy) is not ComputerDelegationPolicy:
            raise ValueError("computer_delegation_policy_invalid")


def computer_delegation_policy_from_value(value) -> ComputerDelegationPolicy:
    if not isinstance(value, Mapping) or set(value) != {
        definition.name for definition in fields(ComputerDelegationPolicy)
    }:
        raise ValueError("computer_delegation_policy_invalid")
    return ComputerDelegationPolicy(**value)


def computer_delegation_policy_schema() -> dict[str, object]:
    """Project detached field descriptions; this metadata grants no authority."""
    return {
        "type": "object",
        "title": "Computer delegation policy",
        "description": (
            "These ceilings bound delegated computer access; they do not limit engine "
            "execution time or grant permission. Existing runs retain their recorded limits. "
            "Lowering these ceilings can block further computer actions; raising them never "
            "expands existing permissions."
        ),
        "properties": {
            definition.name: dict(definition.metadata)
            for definition in fields(ComputerDelegationPolicy)
        },
        "required": [definition.name for definition in fields(ComputerDelegationPolicy)],
        "additionalProperties": False,
    }


def validate_policy_revision(value) -> None:
    if value is not None and (type(value) is not int or not 1 <= value <= MAX_EXACT_INTEGER):
        raise ValueError("computer_delegation_policy_revision_invalid")


def computer_delegation_deadline(started_at: datetime, lifetime_seconds: int) -> datetime:
    """Reject an unrepresentable exact deadline without rounding or clamping."""
    if type(lifetime_seconds) is not int or not 1 <= lifetime_seconds <= MAX_EXACT_INTEGER:
        raise ValueError("computer_delegation_lifetime_invalid")
    try:
        return started_at + timedelta(seconds=lifetime_seconds)
    except OverflowError:
        raise ValueError("computer_delegation_deadline_unrepresentable") from None
