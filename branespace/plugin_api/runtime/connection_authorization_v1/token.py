"""Private material for the fixed code/refresh handlers; no publication authority."""

from __future__ import annotations

import base64
import re
from threading import RLock
from urllib.parse import quote_plus, urlencode

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthCodeExchangeRequest,
    OAuthTokenRefreshRequest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    MAX_SCOPE_COUNT,
    bounded_value,
    parse_protocol_json,
    record,
    text,
)
from branespace.plugin_api.runtime.remote_connection_context_v1 import is_http_bearer_credential

from ._private import _PrivateValue

_REQUESTS = (OAuthCodeExchangeRequest, OAuthTokenRefreshRequest)
_SCOPE = re.compile(r"[\x21\x23-\x5B\x5D-\x7E]{1,128}\Z")


def _invalid():
    raise ValueError("oauth_private_token_material_invalid")


def _visible(value, maximum):
    text(value, maximum)
    if not value.isascii() or any(not 32 <= ord(c) <= 126 for c in value):
        _invalid()
    return value


def canonical_scopes(value):
    """Strict standard scope evidence; repeated/empty tokens are ambiguous."""
    if type(value) is not str:
        _invalid()
    fields = [] if value == "" else value.split(" ")
    if (
        len(fields) > MAX_SCOPE_COUNT
        or len(set(fields)) != len(fields)
        or any(_SCOPE.fullmatch(s) is None for s in fields)
    ):
        _invalid()
    return sorted(fields)


class _TokenCapsule(_PrivateValue):
    __slots__ = ("_request", "_value", "_lock")

    def __init__(self, request, value):
        if type(request) not in _REQUESTS:
            _invalid()
        self._request, self._value, self._lock = request, value, RLock()

    def consume_for(self, request):
        with self._lock:
            expected, value = self._request, self._value
            self.close()
        if type(request) not in _REQUESTS or expected is None or request != expected:
            _invalid()
        return value

    def close(self):
        with self._lock:
            self._request = self._value = None


class OAuthPrivateTokenParameters(_TokenCapsule):
    """One host-selected grant, audience, registration and private grant material."""

    def __init__(self, request, *, parameters):
        fields = {
            "token_endpoint",
            "client_id",
            "client_secret",
            "client_auth_method",
            "resource",
            "scope",
            "grant_type",
        }
        code = type(request) is OAuthCodeExchangeRequest
        fields |= {"code", "code_verifier", "redirect_uri"} if code else {"refresh_token"}
        v = record(bounded_value(parameters, maximum_bytes=65536), fields)
        for field in ("token_endpoint", "resource") + (("redirect_uri",) if code else ()):
            text(v[field], 2048)
        _visible(v["client_id"], 1024)
        canonical_scopes(v["scope"])
        if v["grant_type"] != ("authorization_code" if code else "refresh_token"):
            _invalid()
        if v["client_auth_method"] == "none":
            if v["client_secret"] is not None:
                _invalid()
        elif v["client_auth_method"] in ("client_secret_basic", "client_secret_post"):
            _visible(v["client_secret"], 8192)
        else:
            _invalid()
        if code:
            _visible(v["code"], 8192)
            if (
                type(v["code_verifier"]) is not str
                or re.fullmatch(r"[A-Za-z0-9_-]{43}", v["code_verifier"]) is None
            ):
                _invalid()
        else:
            _visible(v["refresh_token"], 8192)
        super().__init__(request, bounded_value(v, maximum_bytes=65536))


def encode_token_form(parameters):
    """RFC 6749 form encoding, including percent-encoding each Basic credential."""
    p = dict(parameters)
    p.pop("token_endpoint")
    if p["grant_type"] == "authorization_code":
        p.pop("scope")  # Scope was requested at the authorization endpoint (RFC 6749 §4.1.3).
    method, secret = p.pop("client_auth_method"), p.pop("client_secret")
    authorization = None
    if method == "client_secret_basic":
        user = quote_plus(p.pop("client_id"), safe="")
        password = quote_plus(secret, safe="")
        authorization = "Basic " + base64.b64encode((user + ":" + password).encode("ascii")).decode(
            "ascii"
        )
    elif method == "client_secret_post":
        p["client_secret"] = secret
    return urlencode(sorted(p.items())).encode("ascii"), authorization


class OAuthTokenHttpResponse(_TokenCapsule):
    def __init__(self, request, *, status, body):
        if (
            type(status) is not int
            or status not in (200, 400, 401)
            or type(body) is not bytes
            or not 1 <= len(body) <= 65536
        ):
            _invalid()
        super().__init__(request, (status, body))


class OAuthPrivateTokenResult(_TokenCapsule):
    """A proposed response observation, independently checked against host custody."""

    def __init__(self, request, *, observation):
        super().__init__(request, bounded_value(observation, maximum_bytes=65536))


def parse_token_response(*, status, body, requested_scopes):
    """Discard extensions; preserve complete scope-ineligible candidates for quarantine."""
    try:
        v = parse_protocol_json(body, maximum_bytes=65536)
        if not hasattr(v, "keys") or type(status) is not int or status not in (200, 400, 401):
            _invalid()
        if status != 200:
            if any(k in v for k in ("access_token", "refresh_token", "token_type")):
                _invalid()
            error = v.get("error")
            if type(error) is not str or error not in (
                "invalid_request",
                "invalid_client",
                "invalid_grant",
                "unauthorized_client",
                "unsupported_grant_type",
                "invalid_scope",
            ):
                _invalid()
            return bounded_value({"response_kind": "error", "diagnostic_code": error})
        if (
            "error" in v
            or type(v.get("token_type")) is not str
            or v["token_type"].lower() != "bearer"
        ):
            _invalid()
        access = v.get("access_token")
        if not is_http_bearer_credential(access):
            _invalid()
        refresh = v.get("refresh_token")
        if "refresh_token" in v:
            _visible(refresh, 8192)
        expires = v.get("expires_in")
        if type(expires) is not int or not 1 <= expires <= 86400:
            _invalid()
        expected = canonical_scopes(" ".join(requested_scopes))
        scopes = expected if "scope" not in v else canonical_scopes(v["scope"])
        return bounded_value(
            {
                "response_kind": "candidate",
                "access_token": access,
                "refresh_token": refresh,
                "token_type": "Bearer",
                "scopes": scopes,
                "expires_in": expires,
            },
            maximum_bytes=65536,
        )
    except Exception:
        raise ValueError("oauth_private_token_response_invalid") from None
