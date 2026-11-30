"""The finite remote connection membrane; this protocol cannot mint authority."""

from typing import Protocol

from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteEndpointProjection,
)

__all__ = ("RemoteConnectionContextV1", "is_http_bearer_credential")


def is_http_bearer_credential(value: object) -> bool:
    """Admit an opaque, bounded ASCII credential without interpreting its format.

    Providers can use punctuation such as colons. Whitespace, controls and
    non-ASCII bytes are excluded before forming the Authorization field.
    This syntax check supplies no credential or destination authority.
    """
    return (
        type(value) is str
        and 1 <= len(value) <= 8192
        and all(33 <= ord(character) <= 126 for character in value)
    )


class RemoteConnectionContextV1(Protocol):
    @property
    def endpoint_projection(self) -> AgentToolRemoteEndpointProjection: ...

    def require_arguments_schema(self) -> AgentToolArgumentsSchema: ...

    def mark_dispatch_started(self, request_commitment_digest: str) -> int:
        """Return the sealed cutoff in this process's monotonic-nanosecond clock."""
        ...

    def require_secret(self, requirement_name: str) -> str: ...

    def require_oauth_access_token(self) -> str: ...

    def admit_bearer_response(self, bounded_response_bytes: bytes) -> object: ...
