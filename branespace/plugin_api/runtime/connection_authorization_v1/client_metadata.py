"""Public native-client identity documents for MCP Client ID Metadata Documents."""

from branespace.kernel.services.connections.oauth_context.client_metadata import (
    DEFAULT_CLIENT_METADATA_URI,
    validate_client_metadata,
)

__all__ = (
    "validate_client_metadata",
    "DEFAULT_CLIENT_METADATA_URI",
)
