"""Typed protected-resource protocol. Only a host-admitted invocation supplies it."""

from branespace.kernel.services.connections.oauth_context.resource import (
    OAuthProtectedResourceContext,
    send_protected_resource_request,
)

__all__ = (
    "OAuthProtectedResourceContext",
    "send_protected_resource_request",
)
