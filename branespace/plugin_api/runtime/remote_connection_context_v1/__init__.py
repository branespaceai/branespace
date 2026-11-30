"""The finite remote connection membrane; this protocol cannot mint authority."""

from branespace.kernel.ports.external_authorizations.remote_connection import (
    RemoteConnectionContextV1,
    is_http_bearer_credential,
)

__all__ = (
    "RemoteConnectionContextV1",
    "is_http_bearer_credential",
)
