"""Typed Agent execution policy access; independent of engine settings."""

from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicySnapshot,
    agent_run_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyStore


class AgentRunPolicyService:
    def __init__(self, store: AgentRunPolicyStore):
        self._store = store

    def inspect(self) -> AgentRunPolicySnapshot:
        return self._store.inspect()

    def replace(self, *, expected_revision, policy, scope=None) -> AgentRunPolicySnapshot:
        validate_policy_revision(expected_revision)
        return self._store.replace_policy(
            expected_revision=expected_revision,
            scope=scope,
            policy=agent_run_policy_from_value(policy),
        )
