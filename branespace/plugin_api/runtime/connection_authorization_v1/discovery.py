"""Bounded MCP OAuth discovery rules; effects are supplied by a sealed host wire."""

from branespace.kernel.services.connections.oauth_context.discovery import (
    MCP_DISCOVERY_BODY,
    discover_metadata,
    metadata_candidates,
    parse_bearer_challenge,
)

__all__ = (
    "parse_bearer_challenge",
    "metadata_candidates",
    "discover_metadata",
    "MCP_DISCOVERY_BODY",
)
