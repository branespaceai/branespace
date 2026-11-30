"""Private typed response comparison custody; no callbacks, I/O, or authority."""

from threading import current_thread
from weakref import ref

from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
    CredentialResponseUnavailable,
)
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.domain.tools.agent.values.primitives import require_digest

_ISSUER = object()


class _TypedResponseCell:
    """One host issuer's local revocation state, with no reference back to app."""

    __slots__ = ("_open", "_thread", "_binding", "_raw", "_prepared", "__weakref__")

    def __init__(self, binding):
        if type(binding) is not dict:
            raise CredentialResponseUnavailable
        self._binding = dict(binding)
        self._thread, self._open = current_thread(), True
        self._raw = self._prepared = None

    @property
    def active(self):
        return self._open and current_thread() is self._thread

    def bind_raw(self, raw):
        if not self.active or self._raw is not None or raw is None:
            raise CredentialResponseUnavailable
        self._raw = raw

    def prepare(self, raw, digest, reflected):
        if (
            not self.active
            or raw is not self._raw
            or self._raw is None
            or self._prepared is not None
        ):
            raise CredentialResponseUnavailable
        if type(reflected) is not bool:
            raise CredentialResponseUnavailable
        require_digest(digest)
        self._prepared = _PreparedTypedResponse(_ISSUER, self, raw, digest, reflected)
        return self._prepared

    def require_prepared(self, prepared):
        if not self.active or prepared is not self._prepared or prepared._raw is not self._raw:
            raise CredentialResponseUnavailable

    def close(self):
        self._open = False
        self._raw = self._prepared = None
        self._binding = {}


class _PreparedTypedResponse:
    """Exact local scan result consumed only after the writer validates authority."""

    __slots__ = ("_cell", "_raw", "_digest", "_reflected")

    def __init__(self, issuer, cell, raw, digest, reflected):
        if issuer is not _ISSUER or type(cell) is not _TypedResponseCell:
            raise CredentialResponseUnavailable
        self._cell, self._raw = ref(cell), raw
        self._digest, self._reflected = digest, reflected

    @property
    def reflection_blocked(self):
        cell = self._cell()
        if cell is None:
            raise CredentialResponseUnavailable
        cell.require_prepared(self)
        return self._reflected

    def consume(self, *, expected_binding):
        """Pure, one-use identity comparison; no owner callback or native handle."""
        cell = self._cell()
        if cell is None:
            raise CredentialResponseUnavailable
        try:
            cell.require_prepared(self)
            if type(expected_binding) is not dict or expected_binding != cell._binding:
                raise CredentialResponseUnavailable
            return None if self._reflected else self._digest
        finally:
            cell.close()

    def __repr__(self):
        return "<private prepared normalized response>"

    def __copy__(self):
        raise CredentialResponseUnavailable

    def __deepcopy__(self, memo):
        raise CredentialResponseUnavailable

    def __reduce_ex__(self, protocol):
        raise CredentialResponseUnavailable


def typed_response_binding(
    *,
    operation_id,
    source_binding_digest,
    recipient_acceptance_digest,
    dispatch_fence_digest,
    credential_revision,
    credential_use_fence_digest,
    access_token_release_seal_digest,
    protected_resource_dispatch_digest,
):
    """Pure exact join shared by custody creation and the current settlement owner."""
    return {
        "operation_id": operation_id,
        "source_binding_digest": source_binding_digest,
        "recipient_confidentiality_acceptance_digest": recipient_acceptance_digest,
        "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
        "dispatch_fence_digest": dispatch_fence_digest,
        "credential_revision": credential_revision,
        "credential_use_fence_digest": credential_use_fence_digest,
        "protected_resource_dispatch_digest": protected_resource_dispatch_digest,
        "access_token_release_seal_digest": tool_value_digest(
            "connection.authorization.oauth.access_token_release.operation_seal.v1",
            {
                "base_access_token_release_seal_digest": access_token_release_seal_digest,
                "protected_resource_dispatch_digest": protected_resource_dispatch_digest,
                "dispatch_fence_digest": dispatch_fence_digest,
            },
        ),
    }
