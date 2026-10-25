"""Provider-independent commitments for a complete model request.

Tokenization and native serialization belong to providers. These values bind
reported counts to the exact prepared request and selected model; they never
infer a tokenizer from a model name or from its context window.
"""

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from .budgets import ContextBudgetError, ResolvedContextBudget


class TokenCountKind(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class ModelRequestMeasurement:
    request_digest: str
    input_tokens: int | None
    kind: TokenCountKind
    method: str
    request_bytes: int | None = None

    def __post_init__(self):
        if (
            type(self.request_digest) is not str
            or len(self.request_digest) != 64
            or any(character not in "0123456789abcdef" for character in self.request_digest)
            or type(self.method) is not str
            or not self.method
            or self.method != self.method.strip()
        ):
            raise ContextBudgetError("invalid model request measurement")
        object.__setattr__(self, "kind", TokenCountKind(self.kind))
        if self.kind is TokenCountKind.UNSUPPORTED:
            if (
                self.input_tokens is not None
                or type(self.request_bytes) is not int
                or self.request_bytes < 0
            ):
                raise ContextBudgetError(
                    "unsupported measurement requires size evidence and no token claim"
                )
        elif type(self.input_tokens) is not int or self.input_tokens < 0:
            raise ContextBudgetError("invalid model token measurement")
        if self.request_bytes is not None and (
            type(self.request_bytes) is not int or self.request_bytes < 0
        ):
            raise ContextBudgetError("invalid model request size")

    def fits(self, budget: ResolvedContextBudget) -> bool:
        return self.input_tokens is not None and self.input_tokens <= budget.usable_input_tokens(
            estimated=self.kind is TokenCountKind.ESTIMATED
        )

    def require_request(self, native_request: bytes) -> None:
        if (
            type(native_request) is not bytes
            or sha256(native_request).hexdigest() != self.request_digest
        ):
            raise ContextBudgetError("model request changed after measurement")


@dataclass(frozen=True, slots=True)
class ModelContextPreparation:
    """A single target's immutable budget and complete request measurement."""

    budget: ResolvedContextBudget
    measurement: ModelRequestMeasurement

    def require_dispatch(self, *, native_request: bytes, target, facts, policy) -> None:
        self.budget.require_current(target=target, facts=facts, policy=policy)
        self.measurement.require_request(native_request)
        if not self.measurement.fits(self.budget):
            raise ContextBudgetError("complete model request exceeds the resolved context budget")
