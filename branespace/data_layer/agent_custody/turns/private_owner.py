"""The native personal-turn ownership predicate, independent of SQL acquisition."""

from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.governance.identity import ResourceOwnership


def require_turn_ownership(record, owner, ownership):
    if (
        type(ownership) is not ResourceOwnership
        or ownership.resource_id != record.conversation_id
        or (ownership.principal_id, ownership.private_space_id)
        != (owner.principal_id, owner.private_space_id)
    ):
        raise AgentSessionTurnValidationError("Personal turn has no canonical private owner.")
