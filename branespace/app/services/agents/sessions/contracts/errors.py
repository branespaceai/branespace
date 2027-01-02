"""Shared errors for durable Agent Session application operations."""

from __future__ import annotations

from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionOutcomeUnknownError,
)


def preparation_storage_failure(error):
    """Classify a bounded host exception chain without trusting error text."""
    current, seen, outer_transaction_error = error, set(), None
    for _ in range(8):
        if current is None:
            return "busy" if outer_transaction_error is TransactionAdmissionBusy else None
        if id(current) in seen:
            break
        seen.add(id(current))
        if isinstance(current, (TransactionOutcomeUnknownError, TransactionCommittedCleanupError)):
            return "outcome_unknown"
        if outer_transaction_error is None and isinstance(current, TransactionError):
            # The transaction owner's verdict can retain native diagnostics
            # or a rejected refusal as its cause. Uncertainty still wins below.
            outer_transaction_error = type(current)
        current = current.__cause__ or current.__context__
    # A cycle or truncated chain cannot establish a definite capacity failure.
    return None


INITIAL_TOOL_STOP_REASONS = {
    "function_tool_initial_catalog_expired": (
        "Core couldn’t verify that the tool list was up to date before the Agent could start. "
        "Check the connection’s tools before sending again."
    ),
    "function_tool_initial_authority_unconfirmed": (
        "The Agent did not start because Core could no longer verify the approved "
        "profile or its access. Review the profile’s tools and permissions before sending again."
    ),
}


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


class AgentSessionCreationDeleted(AgentSessionError):
    """An exact create receipt and its owner's tombstone prove permanent deletion."""


class AgentSessionNotFound(AgentSessionError):
    pass


class AgentSessionConflict(AgentSessionError):
    pass


class AgentSessionSkillRejected(AgentSessionConflict):
    """An explicit skill selection failed before the turn was recorded."""


class AgentSessionBusy(AgentSessionConflict):
    pass


class AgentSessionUnavailable(AgentSessionError):
    pass


class AgentSessionOutcomeUnknown(AgentSessionUnavailable):
    pass
