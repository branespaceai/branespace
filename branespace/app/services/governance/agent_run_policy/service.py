"""Compose persistence and command admission for Agent model-round policy."""

from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    report_storage_cleanup_failure,
)
from branespace.bootstrap.home.paths import resolve_home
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


def inspect_agent_run_policy(*, home, storage_provider=None):
    try:
        with (
            conversation_storage_scope(resolve_home(home), storage_provider) as provider,
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            result = AgentRunPolicyService(session.agent_run_policy).inspect()
        return result
    except Exception:
        raise AgentRunPolicyUnavailable("agent_run_policy_unavailable") from None


def replace_agent_run_policy(
    *, home, expected_revision, policy, command_origin, storage_provider=None
):
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = agent_run_policy_from_value(policy)
        validate_policy_revision(expected_revision)
    except Exception:
        raise AgentRunPolicyRejected("agent_run_policy_invalid") from None
    committed = False
    acknowledged = False
    try:
        with conversation_storage_scope(resolve_home(home), storage_provider) as provider:
            with provider.session() as session:
                with session.transaction() as scope:
                    result = AgentRunPolicyService(session.agent_run_policy).replace(
                        expected_revision=expected_revision,
                        policy=owned.value(),
                        scope=scope,
                    )
                committed = True
            acknowledged = True
        return result
    except Exception as error:
        if acknowledged:
            report_storage_cleanup_failure()
            return result
        if committed or isinstance(error, TransactionOutcomeUnknownError):
            raise AgentRunPolicyOutcomeUnknown("agent_run_policy_outcome_unknown") from None
        if isinstance(error, AgentRunPolicyRevisionConflict):
            raise AgentRunPolicyConflict("agent_run_policy_revision_conflict") from None
        raise AgentRunPolicyUnavailable("agent_run_policy_unavailable") from None
