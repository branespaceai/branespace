"""Persistence contract for the supported Agent model-round policy."""

from typing import Protocol

from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class AgentRunPolicyCaptureError(ValueError):
    """Missing or inconsistent Run custody cannot supply an execution budget."""


class AgentRunPolicyStore(Protocol):
    def inspect(self) -> AgentRunPolicySnapshot: ...

    def read_captured(
        self, *, run_id: str, require_capture: bool = False
    ) -> AgentRunPolicySnapshot:
        """Read the immutable canonical Job/Run capture in the selected snapshot."""
        ...

    def replace_policy(
        self,
        *,
        expected_revision: int | None,
        policy: AgentRunPolicy,
        scope: TransactionScope | None = None,
    ) -> AgentRunPolicySnapshot: ...
