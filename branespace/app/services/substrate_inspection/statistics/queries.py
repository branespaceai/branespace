from datetime import UTC, datetime

from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.substrate.events.token_usage import (
    TokenUsageSummary,
    token_usage_summary,
)


def read_token_usage(repository: NativeStatsRepository, *, days: int) -> TokenUsageSummary:
    if repository is None:
        raise TypeError("Token usage requires a supplied statistics repository.")
    return token_usage_summary(
        repository,
        days=days,
        today=datetime.now(UTC).date(),
    )
