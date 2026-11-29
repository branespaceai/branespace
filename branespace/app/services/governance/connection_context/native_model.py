"""Single-use native request custody inside a reauthorized provider operation."""

from hashlib import sha256

from branespace.kernel.domain.model_context.native_request import (
    PreparedNativeModelRequest,
    native_request_bytes,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


class NativeModelRequestCustody:
    def __init__(self, prepared):
        if type(prepared) is not PreparedNativeModelRequest:
            raise TypeError("invalid prepared native model request")
        self._prepared = prepared
        self.consumed = False
        self._fallback_consumed = False
        self.authority_denied = False
        self._authority_unavailable = False

    def require_authority(self, guard):
        """Retain an explicit refusal before release, never an uncertain exception."""
        if self.authority_denied:
            return False
        try:
            allowed = guard()
        except Exception:
            self._authority_unavailable = True
            raise
        if allowed is not True and allowed is not False:
            self._authority_unavailable = True
        if allowed is False and not self.consumed:
            self.authority_denied = True
        return allowed

    def consume(self, payload, *, model_revision=None):
        if self.authority_denied:
            raise ValueError("prepared native model request authority denied")
        if self.consumed:
            raise ValueError("prepared native model request already consumed")
        self._prepared.require_core_request(payload)
        expected = self._prepared.facts.model_revision
        if model_revision is not None and expected is not None and model_revision != expected:
            raise ValueError("prepared model revision changed before dispatch")
        self.consumed = True
        return to_json_compatible(self._prepared.native_request)

    def consume_image_fallback(self, payload, native, input_tokens, *, model_revision=None):
        # The plugin bound these exact alternative bytes before the first release.
        # The original admitted count is a conservative ceiling under the same counter.
        self._prepared.require_core_request(payload)
        primary = self._prepared.measurement
        if (
            not self.consumed
            or self._fallback_consumed
            or self.authority_denied
            or self._prepared.image_fallback_digest is None
            or self._prepared.facts.model_revision != model_revision
            or type(input_tokens) is not int
            or primary.input_tokens is None
            or not 0 <= input_tokens <= primary.input_tokens
        ):
            raise ValueError("native image fallback is unavailable")
        reduced = to_json_compatible(native)
        if (
            sha256(native_request_bytes(reduced)).hexdigest()
            != self._prepared.image_fallback_digest
        ):
            raise ValueError("native image fallback changed after preparation")
        self._fallback_consumed = True
        return reduced

    def require_consumed(self, *, typed_failure=False):
        # A closed preflight failure can finish without requesting the native bytes.
        # A refused or unconfirmed authority check retains the host's own outcome.
        if not self.consumed and (
            not typed_failure or self.authority_denied or self._authority_unavailable
        ):
            raise ValueError("provider did not consume the prepared native model request")
