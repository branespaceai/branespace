"""Persistence contract for the supported Agent model-round policy."""

from typing import Protocol

from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)


class AgentRunPolicyStore(Protocol):
    def inspect(self) -> AgentRunPolicySnapshot: ...

    def replace_policy(
        self, *, expected_revision: int | None, policy: AgentRunPolicy
    ) -> AgentRunPolicySnapshot: ...
