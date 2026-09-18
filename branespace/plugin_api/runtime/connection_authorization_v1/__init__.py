"""Fixed first-party effect membranes; importing or constructing a value grants nothing."""

from __future__ import annotations

from threading import RLock
from typing import Protocol

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthBrowserLaunchRequest,
    OAuthMetadataReadRequest,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
)

from ._private import _PrivateValue
from .client_setup import (
    OAuthClientSetupContext,
    OAuthClientSetupHttpResponse,
    encode_client_registration,
    parse_client_setup_result,
)
from .resource import OAuthProtectedResourceContext, send_protected_resource_request
from .token import (
    OAuthPrivateTokenParameters,
    OAuthPrivateTokenResult,
    OAuthTokenHttpResponse,
    encode_token_form,
    parse_token_response,
)

__all__ = (
    "OAuthClientSetupContext",
    "OAuthClientSetupHttpResponse",
    "encode_client_registration",
    "parse_client_setup_result",
    "OAuthProtectedResourceContext",
    "send_protected_resource_request",
    "OAuthEffectContext",
    "OAuthEffectResultSink",
    "OAuthEffectTransport",
    "OAuthMetadataHttpResponse",
    "OAuthPrivateMetadataResult",
    "OAuthPublicMetadataNormalizer",
    "OAuthPrivateBrowserParameters",
    "OAuthPrivateBrowserResult",
    "OAuthPrivateTokenParameters",
    "OAuthPrivateTokenResult",
    "OAuthTokenHttpResponse",
    "encode_token_form",
    "parse_token_response",
)


class OAuthPublicMetadataNormalizer(Protocol):
    def __call__(self, request: OAuthPublicMetadataRequest) -> OAuthPublicMetadataResult: ...


class OAuthEffectTransport(Protocol):
    def exchange_token(
        self, *, request_commitment_digest: str, body: bytes, authorization: str | None
    ) -> OAuthTokenHttpResponse: ...

    def launch_authorization_url(
        self, *, request_commitment_digest: str, authorization_url: str
    ) -> None:
        """One exact URL under the consumed browser reservation; no general navigation."""
        ...

    def read_public_metadata(self, *, request_commitment_digest: str) -> OAuthMetadataHttpResponse:
        """One sealed GET; host currentness, dispatch, DNS/TLS, limits and no redirect."""
        ...


class OAuthEffectResultSink(Protocol):
    def submit_token(self, result: OAuthPrivateTokenResult) -> str: ...

    def submit_browser(self, result: OAuthPrivateBrowserResult) -> str: ...

    def submit_metadata(self, result: OAuthPrivateMetadataResult) -> str:
        """One operation-affine submission; host validates against its transport custody."""
        ...


class OAuthEffectContext(Protocol):
    @property
    def token_parameters(self) -> OAuthPrivateTokenParameters: ...

    def require_token_operation(self, request) -> None: ...

    @property
    def browser_parameters(self) -> OAuthPrivateBrowserParameters: ...

    def require_browser_operation(self, request: OAuthBrowserLaunchRequest) -> None: ...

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


class OAuthPrivateBrowserParameters(_PrivateValue):
    """Minimal browser material for the fixed first-party encoder; one consume."""

    __slots__ = ("_request", "_parameters", "_lock")

    def __init__(self, request: OAuthBrowserLaunchRequest, *, parameters):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            bounded_value,
            record,
        )

        if type(request) is not OAuthBrowserLaunchRequest:
            raise ValueError("authorization_browser_parameters_invalid")
        value = record(
            bounded_value(parameters, maximum_bytes=32768),
            frozenset(
                (
                    "authorization_endpoint",
                    "client_id",
                    "redirect_uri",
                    "resource",
                    "scope",
                    "state",
                    "code_challenge",
                    "code_challenge_method",
                    "response_type",
                )
            ),
        )
        if (
            any(type(v) is not str for v in value.values())
            or value["response_type"] != "code"
            or value["code_challenge_method"] != "S256"
        ):
            raise ValueError("authorization_browser_parameters_invalid")
        self._request, self._parameters, self._lock = (
            request,
            bounded_value(value, maximum_bytes=32768),
            RLock(),
        )

    def consume_for(self, request):
        with self._lock:
            expected, value = self._request, self._parameters
            self.close()
        if (
            type(request) is not OAuthBrowserLaunchRequest
            or expected is None
            or request != expected
        ):
            raise ValueError("authorization_browser_parameters_unavailable")
        return value

    def close(self):
        with self._lock:
            self._request = self._parameters = None


class OAuthPrivateBrowserResult(_PrivateValue):
    __slots__ = ("_request", "_lock")

    def __init__(self, request: OAuthBrowserLaunchRequest):
        if type(request) is not OAuthBrowserLaunchRequest:
            raise ValueError("authorization_browser_result_invalid")
        self._request, self._lock = request, RLock()

    def consume_for(self, request):
        with self._lock:
            expected = self._request
            self.close()
        if (
            type(request) is not OAuthBrowserLaunchRequest
            or expected is None
            or request != expected
        ):
            raise ValueError("authorization_browser_result_unavailable")

    def close(self):
        with self._lock:
            self._request = None


class OAuthMetadataHttpResponse(_PrivateValue):
    """Finite body for the fixed metadata parser; one consume, then invalid."""

    __slots__ = ("_request", "_status", "_body", "_lock", "_discovery")

    def __init__(
        self, request: OAuthMetadataReadRequest, *, status: int, body: bytes, discovery=None
    ):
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
        self._discovery = bounded_value(discovery) if discovery is not None else None
        self._lock = RLock()

    @property
    def discovery(self):
        with self._lock:
            if self._request is None:
                raise ValueError("authorization_metadata_response_unavailable")
            return self._discovery

    def consume_for(self, request: OAuthMetadataReadRequest) -> tuple[int, bytes]:
        with self._lock:
            expected, status, body = self._request, self._status, self._body
            self.close()
        if type(request) is not OAuthMetadataReadRequest or expected is None or request != expected:
            raise ValueError("authorization_metadata_response_unavailable")
        return status, body

    def close(self):
        with self._lock:
            self._request = self._status = self._body = self._discovery = None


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
