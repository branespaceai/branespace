"""Values and outcomes for the initial Web tool review."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionSkillRejected
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesStorageBusy,
    FunctionToolRunRolesToolsChanged,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
)

_UNAVAILABLE = "function_tool_web_turn_unavailable"


class FunctionToolWebTurnUnavailable(RuntimeError):
    def __init__(self):
        super().__init__(_UNAVAILABLE)


class FunctionToolWebTurnToolsChanged(FunctionToolWebTurnUnavailable):
    """Definite refusal during role preparation, before turn submission begins."""


class FunctionToolWebTurnStorageBusy(FunctionToolWebTurnUnavailable):
    """The owner's pre-acceptance database wait expired and the key is unreserved."""


class FunctionToolWebTurnSkillRejected(FunctionToolWebTurnUnavailable):
    """The selected writer rejected the skill and the key is unreserved."""


def submission_refusal(stage, error):
    """Only these causes at their owning stage can prove refusal after a key check."""
    if stage == "roles":
        if isinstance(error, FunctionToolRunRolesToolsChanged):
            return FunctionToolWebTurnToolsChanged()
        if isinstance(error, FunctionToolRunRolesStorageBusy):
            return FunctionToolWebTurnStorageBusy()
    if stage == "submission" and type(error) is AgentSessionSkillRejected:
        return FunctionToolWebTurnSkillRejected()
    return None


class _FunctionToolInitialApprovalExpired(FunctionToolWebTurnUnavailable):
    """A fixed preparation deadline elapsed while waiting without a decision."""


class FunctionToolWebTurnOutcomeUnknown(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_web_turn_outcome_unknown")


class FunctionToolWebTurnDecisionConflict(RuntimeError):
    def __init__(self):
        super().__init__("function_tool_web_turn_decision_conflict")


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolWebInitialSnapshot:
    revision: int
    state: str
    turn_id: str | None
    prepare_result: object | None = field(default=None, repr=False)
    job_id: str | None = None
    run_id: str | None = None
    tool_presenter_ready: bool = False

    def __repr__(self):
        return f"<function-tool Web initial state={self.state}>"


@dataclass(frozen=True, slots=True)
class FunctionToolWebApprovalClosure:
    state: str
    revision: int
    run_id: str
    worker_generation: str


@dataclass(frozen=True, slots=True)
class FunctionToolWebInitialDecisionReceipt:
    state: str
    challenge_id: str
    job_id: str | None = None
    run_id: str | None = None


@dataclass(slots=True, repr=False)
class _InitialDecision:
    packet: SequentialRunChallengePacket
    decision: SequentialRunApprovalDecisionValue
    proof: WebShellPresenterProof
    reply: Future
