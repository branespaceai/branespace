"""Finite binding of two ordinary provider handlers; no invocation authority."""

from collections.abc import Mapping
from typing import Any, Protocol

__all__ = ("RemoteToolClientRegistrationV1",)


class RemoteToolClientRegistrationV1(Protocol):
    def declare_agent_tool_remote_client(self, *, declaration: Mapping[str, Any]) -> None:
        """Join the named catalog/invoke providers after ordinary handler registration."""
        ...
