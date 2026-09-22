"""Owner policy for model rounds in Agent profiles using model-native tools."""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields

from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    validate_policy_revision,
)

CAPABILITY_NAME = "agent.run"
AUTHORITY_PROFILE_ID = "agent.run.policy.execution.v1"
DEFAULT_MAXIMUM_MODEL_ROUNDS = 33
HISTORICAL_MAXIMUM_MODEL_ROUNDS = 33


def is_agent_run_policy_coordinate(*, scope_type: str, scope_id: str, key: str) -> bool:
    return (scope_type, scope_id, key) == ("capability_policy", CAPABILITY_NAME, "execution.v1")


class AgentRunPolicyDenied(ValueError):
    """The next model round exceeds the immutable or current budget."""


class AgentRunPolicyRevisionConflict(ValueError):
    """The canonical policy changed before replacement."""


@dataclass(frozen=True, slots=True)
class AgentRunPolicy:
    maximum_model_rounds: int = field(
        default=DEFAULT_MAXIMUM_MODEL_ROUNDS,
        metadata={
            "type": "integer",
            "title": "Model rounds permitted",
            "description": "Maximum model calls in one Run of an Agent profile using model-native tools.",
            "minimum": 1,
        },
    )

    def __post_init__(self):
        if (
            type(self.maximum_model_rounds) is not int
            or not 1 <= self.maximum_model_rounds <= MAX_EXACT_INTEGER
        ):
            raise ValueError("agent_run_policy_invalid")

    def value(self) -> dict[str, int]:
        return {"maximum_model_rounds": self.maximum_model_rounds}

    def require_permits(self, *, model_round_ordinal: int) -> None:
        if type(model_round_ordinal) is not int or not (
            1 <= model_round_ordinal <= self.maximum_model_rounds
        ):
            raise AgentRunPolicyDenied("agent_run_policy_exceeded")


@dataclass(frozen=True, slots=True)
class AgentRunPolicySnapshot:
    revision: int | None
    policy: AgentRunPolicy

    def __post_init__(self):
        validate_policy_revision(self.revision)
        if type(self.policy) is not AgentRunPolicy:
            raise ValueError("agent_run_policy_invalid")

    def value(self) -> dict[str, object]:
        return {"revision": self.revision, "policy": self.policy.value()}


def agent_run_policy_from_value(value) -> AgentRunPolicy:
    if not isinstance(value, Mapping) or set(value) != {"maximum_model_rounds"}:
        raise ValueError("agent_run_policy_invalid")
    return AgentRunPolicy(**value)


def agent_run_policy_snapshot_from_value(value) -> AgentRunPolicySnapshot:
    if not isinstance(value, Mapping) or set(value) != {"revision", "policy"}:
        raise ValueError("agent_run_policy_snapshot_invalid")
    return AgentRunPolicySnapshot(value["revision"], agent_run_policy_from_value(value["policy"]))


def agent_run_policy_schema() -> dict[str, object]:
    """Detached presentation metadata; grants and plugin strategy remain separate."""
    return {
        "type": "object",
        "title": "Agent model-round policy",
        "description": (
            "This ceiling applies to Agent profiles using model-native tools, including "
            "rounds that only use native computer actions. It does not grant permission "
            "or set an engine's stopping preference. Existing Runs retain their recorded "
            "budget; lowering the ceiling can block further model calls, while raising "
            "it never expands an existing Run's budget."
        ),
        "properties": {
            definition.name: dict(definition.metadata) for definition in fields(AgentRunPolicy)
        },
        "required": [definition.name for definition in fields(AgentRunPolicy)],
        "additionalProperties": False,
    }
