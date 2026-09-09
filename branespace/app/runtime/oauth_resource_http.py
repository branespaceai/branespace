"""An operation-affine HTTPS address consumed by the typed OAuth transport.

The owning host invocation supplies currentness, acknowledged dispatch,
credential custody and response capture. This adapter grants or settles none.
"""

from __future__ import annotations

import re
import time
from threading import current_thread

from branespace.app.runtime.oauth_metadata_http import (
    OAuthMetadataEndpointPin,
    OAuthPublicDnsResolver,
    _MetadataResponse,
    open_oauth_pinned_connection,
)
from branespace.kernel.domain.governance.credential_response_policy import (
    require_unreflected_credential_response,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
    protected_resource_request_commitment,
    require_protected_resource_target,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    digest,
    identity,
    value_digest,
)


class OAuthResourceTransportUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_resource_transport_unavailable")


def prepare_oauth_resource_address(
    *,
    operation_id,
    endpoint,
    target,
    request_digest,
    deadline_epoch_ms,
    resolver,
    require_current,
    consume_address,
    read_access_token,
    receive_response,
):
    """Host-only preparation after capability admission, before the final marker CAS."""
    address = None
    try:
        identity(operation_id)
        digest(request_digest)
        parsed = require_protected_resource_target(target, endpoint=endpoint)
        if type(resolver) is not OAuthPublicDnsResolver or not all(
            callable(f)
            for f in (
                require_current,
                consume_address,
                read_access_token,
                receive_response,
            )
        ):
            raise ValueError
        address = _ApprovedResourceAddress(
            target,
            request_digest,
            deadline_epoch_ms,
            resolver,
            require_current,
            consume_address,
            read_access_token,
            receive_response,
        )
        address._current()
        pin = OAuthMetadataEndpointPin(
            target,
            parsed.hostname,
            parsed.port or 443,
            resolver.resolve(parsed.hostname, parsed.port or 443, remaining=address._remaining),
        )
        address._pin = pin
        address._binding_digest = value_digest(
            "connection.authorization.oauth.approved_resource_address.v1",
            {
                "operation_id": operation_id,
                "request_commitment_digest": request_digest,
                "target_digest": value_digest(
                    "connection.authorization.oauth.protected_resource_target.v1",
                    {"target": target},
                ),
                "host": pin.host,
                "port": pin.port,
                "addresses": list(pin.addresses),
                "network_policy_digest": OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
            },
        )
        address._current()
        return address
    except Exception:
        if address is not None:
            address.close()
        raise OAuthResourceTransportUnavailable from None


class _ApprovedResourceAddress:
    def __init__(self, target, commitment, deadline, resolver, current, consume, read, receive):
        if type(deadline) is not int or not 0 < deadline - time.time_ns() // 1_000_000 <= 60_000:
            raise OAuthResourceTransportUnavailable
        self._deadline = deadline
        self._monotonic_end = time.monotonic() + (deadline - time.time_ns() // 1_000_000) / 1000
        self._target, self._commitment, self._resolver = target, commitment, resolver
        self._require_current, self._consume, self._read, self._receive = (
            current,
            consume,
            read,
            receive,
        )
        self._thread, self._open, self._attempted = current_thread(), True, False
        self._pin = self._binding_digest = None

    @property
    def binding_digest(self):
        self._current()
        digest(self._binding_digest)
        return self._binding_digest

    def _remaining(self):
        value = min(
            (self._deadline - time.time_ns() // 1_000_000) / 1000,
            self._monotonic_end - time.monotonic(),
        )
        if not self._open or current_thread() is not self._thread or not 0 < value <= 60:
            raise OAuthResourceTransportUnavailable
        return value

    def _current(self):
        self._remaining()
        if self._require_current() is not None:
            raise OAuthResourceTransportUnavailable
        self._remaining()

    def _recheck_pin(self):
        self._current()
        if (
            self._resolver.resolve(self._pin.host, self._pin.port, remaining=self._remaining)
            != self._pin.addresses
        ):
            raise OAuthResourceTransportUnavailable
        self._current()

    def _send_once(self, *, method, target, headers, body):
        connection = wire = bearer = None
        try:
            self._current()
            if self._attempted:
                raise OAuthResourceTransportUnavailable
            self._attempted = True
            headers = dict(headers)
            if (
                target != self._target
                or protected_resource_request_commitment(
                    method=method,
                    target=target,
                    headers=headers,
                    body=body,
                )
                != self._commitment
            ):
                raise OAuthResourceTransportUnavailable
            self._recheck_pin()
            # The owner rechecks the exact acknowledged marker before consumption.
            if self._consume(self, self._binding_digest) is not None:
                raise OAuthResourceTransportUnavailable
            connection = open_oauth_pinned_connection(self._pin, remaining=self._remaining)
            self._recheck_pin()
            bearer = self._read()
            if (
                type(bearer) is not str
                or not 1 <= len(bearer) <= 8192
                or re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", bearer) is None
            ):
                raise OAuthResourceTransportUnavailable
            parsed = require_protected_resource_target(target, endpoint=target.partition("?")[0])
            path = parsed.path + ("?" + parsed.query if parsed.query else "")
            extra = "".join(f"{name}: {value}\r\n" for name, value in sorted(headers.items()))
            require_unreflected_credential_response(
                private_value=bearer.encode("ascii"),
                response=target.encode("ascii") + extra.encode("ascii") + body,
                maximum_bytes=1048576 + 8192,
            )
            header = (
                f"{method} {path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
                "Accept-Encoding: identity\r\nConnection: close\r\n"
                f"Authorization: Bearer {bearer}\r\nContent-Length: {len(body)}\r\n{extra}\r\n"
            ).encode("ascii")
            if len(header) > 16384:
                raise OAuthResourceTransportUnavailable
            wire, header, extra = header + body, None, None
            self._current()
            connection.settimeout(min(10, self._remaining()))
            connection.sendall(wire)
            wire = bearer = None
            response = _MetadataResponse(connection, self._remaining, maximum_document=1048576)
            if not 200 <= response.status < 600 or 300 <= response.status < 400:
                raise OAuthResourceTransportUnavailable
            raw = b"" if method == "HEAD" else response.body()
            self._current()
            if self._receive(self, response.status, raw) is not None:
                raise OAuthResourceTransportUnavailable
            return response.status, raw
        except Exception:
            raise OAuthResourceTransportUnavailable from None
        finally:
            wire = bearer = body = None
            self.close()
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    raise OAuthResourceTransportUnavailable from None

    def close(self):
        self._open = False
        self._require_current = self._consume = self._read = self._receive = None
        self._target = self._resolver = self._pin = None

    def __repr__(self):
        return "<private one-use OAuth resource address>"

    def __copy__(self):
        raise OAuthResourceTransportUnavailable

    def __deepcopy__(self, memo):
        raise OAuthResourceTransportUnavailable

    def __reduce_ex__(self, protocol):
        raise OAuthResourceTransportUnavailable
