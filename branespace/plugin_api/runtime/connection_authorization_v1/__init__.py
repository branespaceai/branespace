"""Fixed first-party effect membranes; importing or constructing a value grants nothing."""

from __future__ import annotations

from threading import RLock
from typing import Protocol

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthMetadataReadRequest,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
)

__all__ = (
    "OAuthEffectContext",
    "OAuthEffectResultSink",
    "OAuthEffectTransport",
    "OAuthMetadataHttpResponse",
    "OAuthPrivateMetadataResult",
    "OAuthPublicMetadataNormalizer",
)


class OAuthPublicMetadataNormalizer(Protocol):
    def __call__(self, request: OAuthPublicMetadataRequest) -> OAuthPublicMetadataResult: ...


class OAuthEffectTransport(Protocol):
    def read_public_metadata(self, *, request_commitment_digest: str) -> OAuthMetadataHttpResponse:
        """One sealed GET; host currentness, dispatch, DNS/TLS, limits and no redirect."""
        ...


class OAuthEffectResultSink(Protocol):
    def submit_metadata(self, result: OAuthPrivateMetadataResult) -> str:
        """One operation-affine submission; host validates against its transport custody."""
        ...


class OAuthEffectContext(Protocol):
    @property
    def metadata_role(self) -> str: ...

    @property
    def metadata_source_uri(self) -> str: ...

    @property
    def transport(self) -> OAuthEffectTransport: ...

    @property
    def result_sink(self) -> OAuthEffectResultSink: ...

    def require_metadata_operation(self, request: OAuthMetadataReadRequest) -> None:
        """Validate all exact request and live provider/authority coordinates; no coercion."""
        ...


class _PrivateValue:
    __slots__ = ()

    def __repr__(self):
        return "<private authorization effect value>"

    def __reduce_ex__(self, protocol):
        raise TypeError("authorization_effect_value_not_serializable")

    def __copy__(self):
        raise TypeError("authorization_effect_value_not_copyable")

    def __deepcopy__(self, memo):
        raise TypeError("authorization_effect_value_not_copyable")


class OAuthMetadataHttpResponse(_PrivateValue):
    """Finite body for the fixed metadata parser; one consume, then invalid."""

    __slots__ = ("_request", "_status", "_body", "_lock")

    def __init__(self, request: OAuthMetadataReadRequest, *, status: int, body: bytes):
        if (
            type(request) is not OAuthMetadataReadRequest
            or type(status) is not int
            or status not in (200, 404)
            or type(body) is not bytes
            or not len(body) <= 131_072
            or (status == 200 and not body)
            or (status == 404 and body)
        ):
            raise ValueError("authorization_metadata_response_invalid")
        self._request, self._status, self._body = request, status, body
        self._lock = RLock()

    def consume_for(self, request: OAuthMetadataReadRequest) -> tuple[int, bytes]:
        with self._lock:
            expected, status, body = self._request, self._status, self._body
            self.close()
        if type(request) is not OAuthMetadataReadRequest or expected is None or request != expected:
            raise ValueError("authorization_metadata_response_unavailable")
        return status, body

    def close(self):
        with self._lock:
            self._request = self._status = self._body = None


class OAuthPrivateMetadataResult(_PrivateValue):
    """Proposed bounded public observation, never issuer selection or publication."""

    __slots__ = ("_request", "_document", "_lock")

    def __init__(
        self, request: OAuthMetadataReadRequest, *, document: OAuthPublicMetadataDocument | None
    ):
        if type(request) is not OAuthMetadataReadRequest or (
            document is not None and type(document) is not OAuthPublicMetadataDocument
        ):
            raise ValueError("authorization_metadata_result_invalid")
        self._request, self._document = request, document
        self._lock = RLock()

    def consume_for(self, request: OAuthMetadataReadRequest) -> OAuthPublicMetadataDocument | None:
        with self._lock:
            expected, document = self._request, self._document
            self.close()
        if type(request) is not OAuthMetadataReadRequest or expected is None or request != expected:
            raise ValueError("authorization_metadata_result_unavailable")
        return document

    def close(self):
        with self._lock:
            self._request = self._document = None
