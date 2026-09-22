from datetime import date
from typing import Protocol

from branespace.kernel.domain.substrate.native_stats import NativeStatsDay, NativeStatsObservation


class NativeStatsRepository(Protocol):
    """Persistence and numeric read aggregation, with no provider or UI policy."""

    def record(self, observation: NativeStatsObservation) -> None: ...

    def read_daily(
        self,
        *,
        start: date,
        end: date,
        metric_ids: tuple[str, ...],
        attempt_sources: tuple[tuple[str, str], ...],
    ) -> tuple[NativeStatsDay, ...]: ...
