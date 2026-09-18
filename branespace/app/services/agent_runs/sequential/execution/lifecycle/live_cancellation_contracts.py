"""Leaf content-free contracts for one foreground sequential cancellation."""

from __future__ import annotations

from dataclasses import dataclass

_CANCELLATION_UNAVAILABLE_REASON = "sequential agent cancellation is unavailable."
_CANCELLATION_OUTCOME_UNKNOWN_REASON = "sequential agent cancellation outcome is unknown."


@dataclass(frozen=True, slots=True)
class SequentialAgentRunLiveCancellationRequestResult:
    """Sanitized settlement published from control thread to invocation owner."""

    state: str
    reason_code: str
    delegation_revision: int | None = None

    def __post_init__(self) -> None:
        valid = (
            (
                self.state == "revoked"
                and self.reason_code == "operator_cancelled"
                and type(self.delegation_revision) is int
                and self.delegation_revision >= 1
            )
            or (
                self.state == "unavailable"
                and self.reason_code == _CANCELLATION_UNAVAILABLE_REASON
                and self.delegation_revision is None
            )
            or (
                self.state == "outcome_unknown"
                and self.reason_code == _CANCELLATION_OUTCOME_UNKNOWN_REASON
                and self.delegation_revision is None
            )
        )
        if not valid:
            raise ValueError("foreground sequential Run cancellation result is invalid.")


__all__ = ("SequentialAgentRunLiveCancellationRequestResult",)
