"""Transport-neutral result of an explicit recovery request."""

from dataclasses import dataclass

from branespace.kernel.domain.substrate.operational_failures import OperationalFailure


@dataclass(frozen=True)
class RecoveryOutcome:
    failure: OperationalFailure
    resolved: bool
    resolution_event_id: str | None
