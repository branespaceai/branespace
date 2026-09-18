"""Private custody for one admitted fixed metadata provider; no admission or networking.

The dedicated coordinator must supply an already approved operation, an exact
durable dispatch participant and sealed HTTP reader. This participant cannot
choose a provider, approve discovery, follow a URL, or publish authorization.
"""

from __future__ import annotations

import time
from threading import RLock

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthMetadataReadRequest,
    OAuthMetadataReadResponse,
    OAuthPublicMetadataDocument,
    canonical_oauth_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthMetadataHttpResponse,
    OAuthPrivateMetadataResult,
)


class OAuthMetadataCustodyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_metadata_custody_unavailable")


class OAuthMetadataCustody:
    """One request, one acknowledged dispatch, one checked private/public result pair."""

    def __init__(
        self, *, request, metadata_role, source_uri, require_current, mark_dispatch, read_metadata
    ):
        if (
            type(request) is not OAuthMetadataReadRequest
            or metadata_role not in ("protected_resource", "authorization_server")
            or canonical_oauth_endpoint(source_uri) != source_uri
        ):
            raise OAuthMetadataCustodyUnavailable
        self._request, self._role, self._source = request, metadata_role, source_uri
        self._lock = RLock()
        self._current, self._mark, self._read = require_current, mark_dispatch, read_metadata
        self._open = self._provider_open = True
        self._deadline_ns = (
            time.monotonic_ns()
            + max(0, request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000) * 1_000_000
        )
        self._read_attempted = self._dispatched = self._observed = self._submitted = False
        self._document = self._commitment = None
        self._response = self._result = None
        self._require_current()

    @property
    def context(self):
        self._require_current()
        return _MetadataContext(self)

    @property
    def dispatch_attempted(self):
        return self._read_attempted

    @property
    def dispatch_acknowledged(self):
        return self._dispatched

    def require_metadata_operation(self, request):
        self._require_current()
        if type(request) is not OAuthMetadataReadRequest or request != self._request:
            self.close()
            raise OAuthMetadataCustodyUnavailable

    def _require_current(self, *, provider_required=True):
        try:
            if (
                not self._live(provider_required)
                or self._current() is not None
                or not self._live(provider_required)
            ):
                raise OAuthMetadataCustodyUnavailable
        except Exception:
            self.close()
            raise OAuthMetadataCustodyUnavailable from None

    def _live(self, provider_required):
        return (
            self._open
            and (not provider_required or self._provider_open)
            and time.monotonic_ns() < self._deadline_ns
            and 0
            < self._request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000
            <= 60_000
        )

    def _read_once(self, commitment):
        response = None
        try:
            self._require_current()
            with self._lock:
                if (
                    not self._open
                    or not self._provider_open
                    or self._read_attempted
                    or commitment != self._request.digest
                ):
                    raise OAuthMetadataCustodyUnavailable
                # Latch before the participant call: a failed acknowledgement
                # may have committed and cannot authorize another attempt.
                self._read_attempted = True
            if self._mark(commitment) is not None:
                raise OAuthMetadataCustodyUnavailable
            self._dispatched = True
            self._require_current()
            received = self._read()
            status, body = received[:2]
            discovery = received[2] if len(received) == 3 else None
            self._require_current()
            response = OAuthMetadataHttpResponse(
                self._request, status=status, body=body, discovery=discovery
            )
            # Independently parse transport custody before trusting plugin output.
            document = (
                OAuthPublicMetadataDocument.from_bytes(
                    body, metadata_role=self._role, source_uri=self._source, discovery=discovery
                )
                if status == 200
                else None
            )
            with self._lock:
                if not self._open or not self._provider_open:
                    response.close()
                    raise OAuthMetadataCustodyUnavailable
                self._response, self._document = response, document
                self._observed = True
                return response
        except Exception:
            if type(response) is OAuthMetadataHttpResponse:
                response.close()
            self.close()
            raise OAuthMetadataCustodyUnavailable from None

    def _submit_once(self, result):
        try:
            self._require_current()
            with self._lock:
                if (
                    not self._open
                    or not self._provider_open
                    or self._submitted
                    or not self._observed
                    or type(result) is not OAuthPrivateMetadataResult
                ):
                    raise OAuthMetadataCustodyUnavailable
                self._submitted = True
                self._result = result
                if result.consume_for(self._request) != self._document:
                    raise OAuthMetadataCustodyUnavailable
                self._commitment = value_digest(
                    "connection.authorization.oauth.effect_result_sink.v1",
                    {
                        "request_digest": self._request.digest,
                        "metadata_role": self._role,
                        "source_uri": self._source,
                        "outcome": "absent" if self._document is None else "found",
                        "document_digest": None
                        if self._document is None
                        else self._document.digest,
                    },
                )
                return self._commitment
        except Exception:
            self.close()
            raise OAuthMetadataCustodyUnavailable from None
        finally:
            if type(result) is OAuthPrivateMetadataResult:
                result.close()

    def finish(self, public_response):
        """Called synchronously when the handler returns, before any coordinator release."""
        try:
            with self._lock:
                if not self._provider_open:
                    raise OAuthMetadataCustodyUnavailable
                self._provider_open = False
            self._require_current(provider_required=False)
            response = OAuthMetadataReadResponse(
                getattr(public_response, "payload", public_response)
            )
            with self._lock:
                if (
                    not self._open
                    or not self._submitted
                    or response.payload["operation_id"] != self._request.payload["operation_id"]
                    or response.payload["outcome"] != "succeeded"
                    or response.payload["private_result_commitment_digest"] != self._commitment
                ):
                    raise OAuthMetadataCustodyUnavailable
                document = self._document
                self.close()
                return document
        except Exception:
            raise OAuthMetadataCustodyUnavailable from None
        finally:
            self.close()

    def close(self):
        with self._lock:
            self._open = self._provider_open = False
            for item in (self._response, self._result):
                if item is not None:
                    item.close()
            self._document = self._commitment = self._response = self._result = None
            self._read = self._mark = self._current = None

    def run(self, admitted_handler):
        """Keep exception and synchronous return paths inside the owning custody lifetime."""
        try:
            return self.finish(admitted_handler(self._request, self.context))
        except Exception:
            raise OAuthMetadataCustodyUnavailable from None
        finally:
            self.close()


class _PrivateMembrane:
    __slots__ = ()

    def __repr__(self):
        return "<private metadata effect membrane>"

    def __reduce_ex__(self, protocol):
        raise TypeError("authorization_effect_membrane_not_serializable")

    def __copy__(self):
        raise TypeError("authorization_effect_membrane_not_copyable")

    def __deepcopy__(self, memo):
        raise TypeError("authorization_effect_membrane_not_copyable")


class _MetadataContext(_PrivateMembrane):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    @property
    def metadata_role(self):
        self._custody._require_current()
        return self._custody._role

    @property
    def metadata_source_uri(self):
        self._custody._require_current()
        return self._custody._source

    @property
    def transport(self):
        self._custody._require_current()
        return _MetadataTransport(self._custody)

    @property
    def result_sink(self):
        self._custody._require_current()
        return _MetadataSink(self._custody)

    def require_metadata_operation(self, request):
        return self._custody.require_metadata_operation(request)


class _MetadataTransport(_PrivateMembrane):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def read_public_metadata(self, *, request_commitment_digest):
        return self._custody._read_once(request_commitment_digest)


class _MetadataSink(_PrivateMembrane):
    __slots__ = ("_custody",)

    def __init__(self, custody):
        self._custody = custody

    def submit_metadata(self, result):
        return self._custody._submit_once(result)
