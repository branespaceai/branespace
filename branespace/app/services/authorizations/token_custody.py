"""One sealed token request and independent private response verification."""

from __future__ import annotations

import hmac
import secrets
import time
from threading import RLock

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthCodeExchangeRequest,
    OAuthCodeExchangeResponse,
    OAuthTokenRefreshRequest,
    OAuthTokenRefreshResponse,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import _PrivateValue
from branespace.plugin_api.runtime.connection_authorization_v1.token import (
    OAuthPrivateTokenParameters,
    OAuthPrivateTokenResult,
    OAuthTokenHttpResponse,
    encode_token_form,
    parse_token_response,
)


class OAuthTokenCustodyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_token_custody_unavailable")


class OAuthTokenCustody(_PrivateValue):
    """Only the activated fixed handler sees capsules; the host retains exact evidence."""

    def __init__(self, *, request, require_current, mark_dispatch, load_parameters, post_once):
        if type(request) not in (OAuthCodeExchangeRequest, OAuthTokenRefreshRequest) or not all(
            callable(p) for p in (require_current, mark_dispatch, load_parameters, post_once)
        ):
            raise OAuthTokenCustodyUnavailable
        self._request, self._current, self._mark, self._load, self._post = (
            request,
            require_current,
            mark_dispatch,
            load_parameters,
            post_once,
        )
        self._lock, self._open = RLock(), True
        self._taken = self._attempted = self._submitted = self._finished = False
        self._expected = self._observed = self._commitment = None
        self.dispatched_at_epoch_ms = None
        self._deadline = (
            time.monotonic()
            + max(0, request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000) / 1000
        )
        self.context = _TokenContext(self)

    def require_current(self, request=None):
        if (
            (
                request is not None
                and (type(request) is not type(self._request) or request != self._request)
            )
            or not self._open
            or time.monotonic() >= self._deadline
        ):
            raise OAuthTokenCustodyUnavailable
        if self._current() is not None or not self._open or time.monotonic() >= self._deadline:
            raise OAuthTokenCustodyUnavailable

    def parameters(self):
        self.require_current()
        with self._lock:
            if self._taken:
                raise OAuthTokenCustodyUnavailable
            self._taken = True
        material = self._load()
        try:
            if type(material) is not OAuthPrivateTokenParameters:
                raise OAuthTokenCustodyUnavailable
            self._expected = material.consume_for(self._request)
            self.require_current()
            return OAuthPrivateTokenParameters(self._request, parameters=self._expected)
        finally:
            if type(material) is OAuthPrivateTokenParameters:
                material.close()

    def exchange(self, *, commitment, body, authorization):
        self.require_current()
        with self._lock:
            if self._attempted or self._expected is None or commitment != self._request.digest:
                raise OAuthTokenCustodyUnavailable
            self._attempted = True
        expected_body = expected_header = None
        try:
            expected_body, expected_header = encode_token_form(self._expected)
            if (
                type(body) is not bytes
                or not hmac.compare_digest(body, expected_body)
                or (authorization is None) != (expected_header is None)
                or (
                    authorization is not None
                    and (
                        type(authorization) is not str
                        or not hmac.compare_digest(authorization, expected_header)
                    )
                )
            ):
                raise OAuthTokenCustodyUnavailable
            self.require_current()
            self.dispatched_at_epoch_ms = time.time_ns() // 1_000_000
            if self._mark(self._request.digest) is not None:
                raise OAuthTokenCustodyUnavailable
            self.require_current()
            status, received = self._post(body=body, authorization=authorization)
            # A successful transport is not a successful authorization. Retain the
            # independently parsed observation even if subsequent live admission fails.
            self._observed = parse_token_response(
                status=status,
                body=received,
                requested_scopes=self._expected["scope"].split() if self._expected["scope"] else (),
            )
            self.require_current()
            return OAuthTokenHttpResponse(self._request, status=status, body=received)
        except Exception:
            raise OAuthTokenCustodyUnavailable from None
        finally:
            expected_body = expected_header = body = authorization = None

    def submit(self, result):
        self.require_current()
        with self._lock:
            if (
                self._submitted
                or self._observed is None
                or type(result) is not OAuthPrivateTokenResult
            ):
                raise OAuthTokenCustodyUnavailable
            self._submitted = True
        proposal = result.consume_for(self._request)
        if not hmac.compare_digest(
            canonical_json_bytes(proposal), canonical_json_bytes(self._observed)
        ):
            raise OAuthTokenCustodyUnavailable
        self.require_current()
        self._commitment = value_digest(
            "connection.authorization.oauth.effect_result_sink.v1",
            {
                "request_digest": self._request.digest,
                "effect_kind": "code_exchange"
                if type(self._request) is OAuthCodeExchangeRequest
                else "refresh",
                "outcome": "observed",
                "submission_nonce": secrets.token_hex(32),
            },
        )
        return self._commitment

    def finish(self, response):
        self.require_current()
        expected_type = (
            OAuthCodeExchangeResponse
            if type(self._request) is OAuthCodeExchangeRequest
            else OAuthTokenRefreshResponse
        )
        with self._lock:
            if (
                self._finished
                or type(response) is not expected_type
                or self._observed is None
                or self._commitment is None
                or response.payload["operation_id"] != self._request.payload["operation_id"]
                or response.payload["outcome"] != "succeeded"
                or response.payload["private_result_commitment_digest"] != self._commitment
            ):
                raise OAuthTokenCustodyUnavailable
            self._finished = True
        return self._commitment, OAuthPrivateTokenResult(self._request, observation=self._observed)

    def quarantine_observation(self):
        """Host-only complete observation after dispatch/currentness failure; never eligibility."""
        return (
            None
            if self._observed is None
            else OAuthPrivateTokenResult(self._request, observation=self._observed)
        )

    def close(self):
        with self._lock:
            self._open = False
            self._expected = self._observed = self._commitment = None
            self._current = self._mark = self._load = self._post = None


class _TokenContext(_PrivateValue):
    __slots__ = ("_custody", "transport", "result_sink")

    def __init__(self, custody):
        self._custody = custody
        self.transport, self.result_sink = _TokenTransport(custody), _TokenSink(custody)

    def require_token_operation(self, request):
        self._custody.require_current(request)

    @property
    def token_parameters(self):
        return self._custody.parameters()


class _TokenTransport(_PrivateValue):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def exchange_token(self, *, request_commitment_digest, body, authorization):
        return self._custody.exchange(
            commitment=request_commitment_digest, body=body, authorization=authorization
        )


class _TokenSink(_PrivateValue):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def submit_token(self, result):
        return self._custody.submit(result)
