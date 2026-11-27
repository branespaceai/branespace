"""Shared errors for durable Agent Session application operations."""

from __future__ import annotations

COMPUTER_OPERATION_STOP_REASONS = {
    "computer_operation_approval_expired": (
        "The approval request expired before this computer operation started, so that "
        "operation did not run. Review the turn activity before deciding whether to "
        "submit a new request."
    ),
    "computer_operation_approval_denied": (
        "You declined this computer action. The action did not run. Earlier steps are in the activity."
    ),
    "computer_resource_unavailable": (
        "The selected computer was unavailable for the next action. That action did not start. "
        "Review the activity for earlier steps before trying again."
    ),
}


class AgentSessionError(RuntimeError):
    """Base error for the transport-neutral durable Agentic session service."""


class AgentSessionNotFound(AgentSessionError):
    pass


class AgentSessionConflict(AgentSessionError):
    pass


class AgentSessionBusy(AgentSessionConflict):
    pass


class AgentSessionUnavailable(AgentSessionError):
    pass


class AgentSessionOutcomeUnknown(AgentSessionUnavailable):
    pass
