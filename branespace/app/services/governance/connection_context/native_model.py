"""Single-use native request custody inside a reauthorized provider operation."""

from branespace.kernel.domain.model_context.native_request import PreparedNativeModelRequest
from branespace.kernel.domain.substrate.json_values import to_json_compatible


class NativeModelRequestCustody:
    def __init__(self, prepared):
        if type(prepared) is not PreparedNativeModelRequest:
            raise TypeError("invalid prepared native model request")
        self._prepared = prepared
        self.consumed = False

    def consume(self, payload, *, model_revision=None):
        if self.consumed:
            raise ValueError("prepared native model request already consumed")
        self._prepared.require_core_request(payload)
        expected = self._prepared.facts.model_revision
        if model_revision is not None and expected is not None and model_revision != expected:
            raise ValueError("prepared model revision changed before dispatch")
        self.consumed = True
        return to_json_compatible(self._prepared.native_request)

    def require_consumed(self):
        if not self.consumed:
            raise ValueError("provider did not consume the prepared native model request")
