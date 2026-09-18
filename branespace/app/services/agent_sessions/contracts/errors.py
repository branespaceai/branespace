"""Shared errors for durable Agent Session application operations."""

from __future__ import annotations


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
