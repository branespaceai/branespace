"""Optional operator preferences. Providers own model support and wire values."""

from typing import Literal, get_args

ReasoningEffort = Literal["default", "none", "minimal", "low", "medium", "high", "xhigh", "max"]
PROFILE_REASONING_SCOPE = "agent.run.profile"
PROFILE_REASONING_KEY = "reasoning_effort"
REASONING_EFFORTS = frozenset(get_args(ReasoningEffort))


def validate_reasoning_effort(value):
    if value is not None and (type(value) is not str or value not in REASONING_EFFORTS):
        raise ValueError("Invalid reasoning effort.")
    return value
