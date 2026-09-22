from datetime import UTC, datetime
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.services.events.token_usage import TokenUsageSummary, token_usage_summary


def read_token_usage(app_home: Path, *, days: int) -> TokenUsageSummary:
    return token_usage_summary(
        SQLiteNativeStatsRepository(database_path(app_home)),
        days=days,
        today=datetime.now(UTC).date(),
    )
