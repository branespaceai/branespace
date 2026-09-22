"""Canonical policy custody shared by inspection and model admission."""

from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    CanonicalSettingRevisionConflict,
    EventBackedSettingStore,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicyRevisionConflict,
    AgentRunPolicySnapshot,
    agent_run_policy_from_value,
)

AGENT_RUN_POLICY_COORDINATE = {
    "scope_type": "capability_policy",
    "scope_id": "agent.run",
    "key": "execution.v1",
}


def _snapshot(setting, revision):
    return AgentRunPolicySnapshot(
        revision,
        AgentRunPolicy() if setting is None else agent_run_policy_from_value(setting.value),
    )


class SQLiteAgentRunPolicyStore(EventBackedSettingStore):
    def __init__(self, database):
        super().__init__(database, coordinate=AGENT_RUN_POLICY_COORDINATE)

    def inspect(self) -> AgentRunPolicySnapshot:
        return _snapshot(*self.get_current())

    def replace_policy(self, *, expected_revision, policy) -> AgentRunPolicySnapshot:
        if type(policy) is not AgentRunPolicy:
            raise ValueError("agent_run_policy_invalid")
        try:
            return _snapshot(
                *self.replace(
                    expected_revision=expected_revision,
                    value=policy.value(),
                    require_valid_current=agent_run_policy_from_value,
                )
            )
        except CanonicalSettingRevisionConflict:
            raise AgentRunPolicyRevisionConflict("agent_run_policy_revision_conflict") from None


def read_agent_run_policy(connection) -> AgentRunPolicySnapshot:
    """Participate in the caller's admission transaction when it already owns one."""
    return SQLiteAgentRunPolicyStore(connection).inspect()
