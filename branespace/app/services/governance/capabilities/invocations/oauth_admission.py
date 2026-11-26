"""One host-created direct invocation, consumed before credential maintenance."""

from threading import Lock

from branespace.app.runtime.oauth.resource_http import OAuthPublicDnsResolver
from branespace.app.services.governance.authorizations.custody.resource import (
    ProtectedResourceOAuthContext,
)
from branespace.plugin_api.runtime.connection_authorization_v1._private import _PrivateValue


class DirectOAuthAdmission(_PrivateValue):
    def __init__(self, request, runtime):
        self._request, self._runtime = request, runtime
        self._lock, self._consumed = Lock(), False

    def consume(self, request, runtime):
        with self._lock:
            self._require_available(request, runtime)
            self._consumed = True

    def require_available(self, request, runtime):
        """Pure pre-entry inspection; only consume permits maintenance or writes."""
        with self._lock:
            self._require_available(request, runtime)

    def _require_available(self, request, runtime):
        if self._consumed or request is not self._request or runtime is not self._runtime:
            raise ValueError("oauth_direct_admission_unavailable")


class _DirectEntryDenied(Exception):
    def __init__(self, preparation):
        self.preparation = preparation


class _DirectOAuthContext(ProtectedResourceOAuthContext):
    def __init__(self, owner):
        self._owner = owner
        self._initialize(
            authorization=owner.authorization,
            runtime_scope=owner.scope,
            resolver=OAuthPublicDnsResolver(),
            vault=owner.prepared.vault,
            commitments=owner.authorization.typed_binding_commitments,
            operation_id=owner.envelope.invocation_id,
            deadline_ns=owner.deadline_ns,
            fences=owner.record.reservation.payload["oauth_fences"],
        )

    def _require_local(self):
        super()._require_local()
        owner = self._owner
        owner._require_open()
        if (
            owner._busy
            or owner._writer_unknown
            or (self._acknowledged and owner.record.dispatch != self._dispatch)
        ):
            raise ValueError("oauth_direct_context_unavailable")

    def _require_current(self):
        self._require_local()
        self._owner.require_current()
        self._require_local()

    def _require_after_owned_transition(self):
        self._require_local()
        self._owner.require_acknowledged_current()

    def _require_address_preparation_current(self):
        self._require_local()

    def _require_transport_local(self):
        self._require_local()

    def _require_transport_token_entry(self):
        self._require_local()

    def _require_vault_entry(self):
        self._require_local()

    def _release_custodied_bearer(self):
        return self._bearer._release_oauth_access_token_from_host_continuation()

    def _mark_dispatch(self, record):
        owner = self._owner
        owner.record = owner.write(
            "mark_dispatch",
            expected=owner.record,
            base=owner.base,
            protected_resource_dispatch=record,
        )
        return owner.record.dispatch

    def _invalidate_recipient(self):
        if self._bearer is None or not self._bearer.reflection_blocked:
            raise ValueError("oauth_direct_rejection_unavailable")
        self._owner.settle(state="outcome_unknown", diagnostic="credential_reflection_blocked")
