"""Private, one-call catalog context. It is never restored from journal facts."""

from __future__ import annotations

import time
from threading import current_thread

from branespace.app.services.governance.connections.catalog.credentials import (
    create_catalog_bearer_custody,
    release_catalog_oauth,
)
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    report_catalog_review_failure,
)
from branespace.app.services.governance.secrets.mcp_bearer_response import (
    MCP_NORMALIZED_RESPONSE_LIMIT,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value


class RemoteCatalogContextUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("remote_catalog_context_unavailable")


class _CatalogContext:
    __slots__ = (
        "_owner",
        "_requirement",
        "_scope",
        "_route",
        "_record",
        "_prefix",
        "_pin",
        "_cutoff",
        "_thread",
        "_open",
        "_attempted",
        "_acknowledged",
        "_poisoned",
        "_bearer",
        "_raw_admission",
        "_reflection_fence_unconfirmed",
        "_require_parent_current",
        "_observations",
    )

    def __init__(
        self,
        owner,
        requirement,
        scope,
        route,
        record,
        pin,
        cutoff,
        *,
        prefix,
        observations,
        require_parent_current=None,
    ):
        self._owner, self._requirement, self._scope = owner, requirement, scope
        self._route, self._record, self._pin = route, record, pin
        self._prefix = prefix
        self._cutoff, self._thread = cutoff, current_thread()
        self._open, self._attempted, self._acknowledged, self._poisoned = True, False, False, False
        self._bearer, self._raw_admission = None, None
        self._reflection_fence_unconfirmed = False
        self._require_parent_current = require_parent_current
        self._observations = observations

    def __repr__(self):
        return "<private catalog operation context>"

    def __reduce_ex__(self, protocol):
        raise RemoteCatalogContextUnavailable

    def __copy__(self):
        raise RemoteCatalogContextUnavailable

    def __deepcopy__(self, memo):
        raise RemoteCatalogContextUnavailable

    @property
    def endpoint_projection(self):
        self._require_live()
        return self._pin.projection

    def mark_dispatch_started(self, request_commitment_digest):
        try:
            self._require_live()
            if self._attempted:
                raise RemoteCatalogContextUnavailable
            # An unacknowledged call may still have committed. Never try twice.
            self._attempted = True
            if (
                type(request_commitment_digest) is not str
                or request_commitment_digest != self._record.payload["request_commitment_digest"]
            ):
                raise RemoteCatalogContextUnavailable
            cutoff = self._scope._run_while_active(lambda: self._owner._mark(self))
            if type(cutoff) is not int or not time.monotonic_ns() < cutoff <= self._cutoff:
                raise RemoteCatalogContextUnavailable
            self._cutoff, self._acknowledged = cutoff, True
            return cutoff
        except Exception as error:
            report_catalog_review_failure(error, phase="dispatch")
            self._poisoned = True
            raise RemoteCatalogContextUnavailable from None

    def require_arguments_schema(self):
        return self._unavailable()

    def require_secret(self, requirement_name):
        try:
            self._require_live()
            if self._bearer is None:
                self._bearer = create_catalog_bearer_custody(self)
            return self._bearer.release_static_bearer(requirement_name)
        except Exception as error:
            report_catalog_review_failure(error, phase="credential_release")
            return self._unavailable()

    def require_oauth_access_token(self):
        try:
            if self._bearer is None:
                released = release_catalog_oauth(self)
                if released is not NotImplemented:
                    return released
            self._require_live()
            if self._bearer is None:
                self._bearer = create_catalog_bearer_custody(self)
            return self._bearer.release_oauth_access_token()
        except Exception as error:
            report_catalog_review_failure(error, phase="credential_release")
            return self._unavailable()

    def admit_bearer_response(self, bounded_response_bytes):
        try:
            self._require_live()
            if self._bearer is None:
                raise RemoteCatalogContextUnavailable
            self._raw_admission = self._bearer.admit_raw(bounded_response_bytes)
            return self._raw_admission
        except Exception as error:
            report_catalog_review_failure(error, phase="response_admission")
            return self._unavailable()

    def _admit_normalized(self, payload):
        self._require_live()
        if self._requirement.authority.payload["bearer_response_guard_digest"] is None:
            return None
        if self._bearer is None:
            return self._unavailable()
        return self._bearer.admit_normalized(
            canonical_json_bytes(
                bounded_json_value(
                    payload, maximum_bytes=MCP_NORMALIZED_RESPONSE_LIMIT, maximum_depth=4
                )
            ),
            raw_admission=self._raw_admission,
        )

    @property
    def _reflection_blocked(self):
        return self._bearer is not None and self._bearer.reflection_blocked

    def _unavailable(self):
        self._poisoned = True
        raise RemoteCatalogContextUnavailable

    def _require_local(self):
        # Check thread before touching runtime locks: a provider may join a
        # misbehaving callback thread while holding its own invocation scope.
        if (
            current_thread() is not self._thread
            or not self._open
            or self._poisoned
            or self._owner._closed.is_set()
            or self._owner._authority._closed
            or self._owner._live is not self
            or time.monotonic_ns() >= self._cutoff
            or time.time_ns() // 1_000_000 >= self._record.payload["deadline_epoch_ms"]
        ):
            raise RemoteCatalogContextUnavailable
        self._scope._run_while_active(lambda: None)

    def _require_live(self):
        self._require_local()
        if self._require_parent_current is not None:
            try:
                self._require_parent_current()
            except Exception:
                self._unavailable()

    def _close(self):
        self._open = False
        if self._observations is not None:
            self._observations.close()
        if self._bearer is not None:
            self._bearer.close()
        self._raw_admission = None


_RELEASE_METHODS = tuple(
    (name, getattr(_CatalogContext, name))
    for name in ("_require_live", "_require_local", "require_oauth_access_token")
)
