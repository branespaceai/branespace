"""A provider's complete native request and its scoped counting evidence."""

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible

from .budgets import ContextBudgetError, ModelContextFacts
from .preparation import ModelRequestMeasurement


def native_request_bytes(value: Mapping[str, Any]) -> bytes:
    return canonical_json_bytes(to_json_compatible(value))


@dataclass(frozen=True, slots=True, repr=False)
class PreparedNativeModelRequest:
    core_request_digest: str
    native_request: Mapping[str, Any]
    facts: ModelContextFacts
    measurement: ModelRequestMeasurement
    image_fallback_digest: str | None = None

    def __post_init__(self):
        if (
            type(self.core_request_digest) is not str
            or len(self.core_request_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.core_request_digest)
            or not isinstance(self.native_request, Mapping)
            or type(self.facts) is not ModelContextFacts
            or type(self.measurement) is not ModelRequestMeasurement
        ):
            raise ContextBudgetError("invalid prepared native model request")
        alternative = self.image_fallback_digest
        if alternative is not None and (
            type(alternative) is not str
            or len(alternative) != 64
            or any(c not in "0123456789abcdef" for c in alternative)
            or alternative == self.measurement.request_digest
        ):
            raise ContextBudgetError("invalid native image fallback")
        native = freeze_json_like(to_json_compatible(self.native_request))
        self.measurement.require_request(native_request_bytes(native))
        object.__setattr__(self, "native_request", native)

    def require_core_request(self, payload):
        if sha256(native_request_bytes(payload)).hexdigest() != self.core_request_digest:
            raise ContextBudgetError("model input changed after native preparation")


def prepared_native_model_request(
    *, core_request, native_request, facts, input_tokens, kind, method, image_fallback=None
):
    """SDK builder; tokenization and capacity discovery remain provider-owned."""
    native_bytes = native_request_bytes(native_request)
    return PreparedNativeModelRequest(
        core_request_digest=sha256(native_request_bytes(core_request)).hexdigest(),
        native_request=native_request,
        facts=facts,
        image_fallback_digest=(
            sha256(native_request_bytes(image_fallback)).hexdigest()
            if image_fallback is not None
            else None
        ),
        measurement=ModelRequestMeasurement(
            sha256(native_bytes).hexdigest(),
            input_tokens,
            kind,
            method,
            len(native_bytes),
        ),
    )
