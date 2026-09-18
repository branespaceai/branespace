"""One browser invocation, with state released only after durable dispatch acknowledgement."""

from __future__ import annotations

import secrets
import time
from threading import RLock
from urllib.parse import parse_qsl, urlencode

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthBrowserLaunchRequest,
    OAuthBrowserLaunchResponse,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthPrivateBrowserParameters,
    OAuthPrivateBrowserResult,
    _PrivateValue,
)


class OAuthBrowserCustodyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_browser_custody_unavailable")


class OAuthBrowserCustody(_PrivateValue):
    def __init__(self, *, request, require_current, mark_dispatch, load_parameters, open_url):
        if type(request) is not OAuthBrowserLaunchRequest or not all(
            callable(p) for p in (require_current, mark_dispatch, load_parameters, open_url)
        ):
            raise OAuthBrowserCustodyUnavailable
        self._request, self._current, self._mark, self._load, self._open_url = (
            request,
            require_current,
            mark_dispatch,
            load_parameters,
            open_url,
        )
        self._lock, self._open = RLock(), True
        self._parameters_taken = self._launch_attempted = self._launched = self._submitted = False
        self._expected = self._commitment = None
        self._deadline = (
            time.monotonic()
            + max(0, request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000) / 1000
        )
        self.context = _BrowserContext(self)

    def require_current(self, request=None):
        if (
            (
                request is not None
                and (type(request) is not OAuthBrowserLaunchRequest or request != self._request)
            )
            or not self._open
            or time.monotonic() >= self._deadline
        ):
            raise OAuthBrowserCustodyUnavailable
        if self._current() is not None or not self._open or time.monotonic() >= self._deadline:
            raise OAuthBrowserCustodyUnavailable

    def parameters(self):
        self.require_current()
        with self._lock:
            if self._parameters_taken:
                raise OAuthBrowserCustodyUnavailable
            self._parameters_taken = True
        self._mark(self._request.digest)
        self.require_current()
        material = self._load()
        try:
            if type(material) is not OAuthPrivateBrowserParameters:
                raise OAuthBrowserCustodyUnavailable
            self._expected = material.consume_for(self._request)
            self.require_current()
            return OAuthPrivateBrowserParameters(self._request, parameters=self._expected)
        finally:
            if type(material) is OAuthPrivateBrowserParameters:
                material.close()

    def launch(self, commitment, url):
        self.require_current()
        with self._lock:
            if (
                self._launch_attempted
                or self._expected is None
                or commitment != self._request.digest
            ):
                raise OAuthBrowserCustodyUnavailable
            self._launch_attempted = True
        try:
            if type(url) is not str or len(url) > 65536:
                raise OAuthBrowserCustodyUnavailable
            endpoint, separator, query = url.partition("?")
            pairs = parse_qsl(
                query,
                keep_blank_values=True,
                strict_parsing=True,
                encoding="utf-8",
                errors="strict",
                max_num_fields=8,
            )
            if (
                not separator
                or endpoint != self._expected["authorization_endpoint"]
                or pairs
                != sorted(
                    (k, v) for k, v in self._expected.items() if k != "authorization_endpoint"
                )
                or urlencode(pairs) != query
            ):
                raise OAuthBrowserCustodyUnavailable
            self.require_current()
            accepted = self._open_url(url)
            self.require_current()
            if accepted is not True:
                raise OAuthBrowserCustodyUnavailable
            self._launched = True
        except Exception:
            raise OAuthBrowserCustodyUnavailable from None

    def submit(self, result):
        self.require_current()
        with self._lock:
            if (
                self._submitted
                or not self._launched
                or type(result) is not OAuthPrivateBrowserResult
            ):
                raise OAuthBrowserCustodyUnavailable
            self._submitted = True
        result.consume_for(self._request)
        self.require_current()
        self._commitment = value_digest(
            "connection.authorization.oauth.effect_result_sink.v1",
            {
                "request_digest": self._request.digest,
                "effect_kind": "browser_launch",
                "outcome": "accepted",
                "submission_nonce": secrets.token_hex(32),
            },
        )
        return self._commitment

    def finish(self, response):
        self.require_current()
        if (
            type(response) is not OAuthBrowserLaunchResponse
            or not self._launched
            or self._commitment is None
            or (
                response.payload["operation_id"] != self._request.payload["operation_id"]
                or response.payload["outcome"] != "succeeded"
                or response.payload["private_result_commitment_digest"] != self._commitment
            )
        ):
            raise OAuthBrowserCustodyUnavailable
        return self._commitment

    def close(self):
        with self._lock:
            self._open = False
            self._expected = None


class _BrowserContext(_PrivateValue):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def require_browser_operation(self, request):
        self._custody.require_current(request)

    @property
    def browser_parameters(self):
        return self._custody.parameters()

    @property
    def transport(self):
        return _BrowserTransport(self._custody)

    @property
    def result_sink(self):
        return _BrowserSink(self._custody)


class _BrowserTransport(_PrivateValue):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def launch_authorization_url(self, *, request_commitment_digest, authorization_url):
        self._custody.launch(request_commitment_digest, authorization_url)


class _BrowserSink(_PrivateValue):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def submit_browser(self, result):
        return self._custody.submit(result)
