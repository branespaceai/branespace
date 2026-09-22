"""Compose persistence and command admission for Agent model-round policy."""

from contextlib import closing

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.agent_run_policy import (
    SQLiteAgentRunPolicyStore,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicyRevisionConflict,
    agent_run_policy_from_value,
    validate_policy_revision,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.permissions.agent_run_policy import (
    AgentRunPolicyService,
)

_COMMAND = "kernel.agent_run_policy.replace"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))


class AgentRunPolicyUnavailable(RuntimeError):
    pass


class AgentRunPolicyRejected(AgentRunPolicyUnavailable):
    pass


class AgentRunPolicyConflict(AgentRunPolicyUnavailable):
    pass


class AgentRunPolicyOutcomeUnknown(AgentRunPolicyUnavailable):
    pass


def inspect_agent_run_policy(*, home):
    try:
        with closing(connect_readonly_database(database_path(resolve_home(home)))) as connection:
            return AgentRunPolicyService(SQLiteAgentRunPolicyStore(connection)).inspect()
    except Exception:
        raise AgentRunPolicyUnavailable("agent_run_policy_unavailable") from None


def replace_agent_run_policy(*, home, expected_revision, policy, command_origin):
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = agent_run_policy_from_value(policy)
        validate_policy_revision(expected_revision)
    except Exception:
        raise AgentRunPolicyRejected("agent_run_policy_invalid") from None
    committed = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as connection:
            result = AgentRunPolicyService(SQLiteAgentRunPolicyStore(connection)).replace(
                expected_revision=expected_revision, policy=owned.value()
            )
            committed = True
            return result
    except AgentRunPolicyRevisionConflict:
        raise AgentRunPolicyConflict("agent_run_policy_revision_conflict") from None
    except TransactionOutcomeUnknownError:
        raise AgentRunPolicyOutcomeUnknown("agent_run_policy_outcome_unknown") from None
    except Exception:
        if committed:
            raise AgentRunPolicyOutcomeUnknown("agent_run_policy_outcome_unknown") from None
        raise AgentRunPolicyUnavailable("agent_run_policy_unavailable") from None
