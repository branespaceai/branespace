from dataclasses import dataclass
from datetime import date, timedelta

from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_EVENT_SOURCE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    MAX_STAT_VALUE,
    OUTPUT_TOKENS,
    AgentRunStatsScope,
    AgentRunTokenUsage,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository


def agent_run_token_usage(
    repository: NativeStatsRepository, scopes: tuple[AgentRunStatsScope, ...]
) -> dict[str, AgentRunTokenUsage | None]:
    """Project exact Run scopes in one batch; no provider or engine knowledge."""
    result = {}
    for invocation_id, row in repository.read_agent_runs(scopes).items():
        inputs, outputs = row.values.get(INPUT_TOKENS), row.values.get(OUTPUT_TOKENS)
        total = None if inputs is None and outputs is None else (inputs or 0) + (outputs or 0)
        numbers = (
            inputs,
            outputs,
            total,
            row.attempted_calls,
            row.reported_calls,
            row.incomplete_calls,
        )
        if any(
            value is not None and (type(value) is not int or not 0 <= value <= MAX_STAT_VALUE)
            for value in numbers
        ):
            result[invocation_id] = None
            continue
        result[invocation_id] = AgentRunTokenUsage(
            inputs, outputs, total, row.attempted_calls, row.reported_calls, row.incomplete_calls
        )
    return result


@dataclass(frozen=True)
class DailyTokenUsage:
    date: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    reported_calls: int
    unreported_calls: int


@dataclass(frozen=True)
class TokenUsageSummary:
    days: int
    timezone: str
    start_date: str
    end_date: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    reported_calls: int
    unreported_calls: int
    daily: tuple[DailyTokenUsage, ...]


def token_usage_summary(
    repository: NativeStatsRepository, *, days: int, today: date
) -> TokenUsageSummary:
    if type(days) is not int or days not in {7, 30, 90}:
        raise ValueError("Unsupported token usage period.")
    start = today - timedelta(days=days - 1)
    records = {
        row.day: row
        for row in repository.read_daily(
            start=start,
            end=today,
            metric_ids=(INPUT_TOKENS, OUTPUT_TOKENS),
            attempt_sources=(
                (MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_EVENT_SOURCE),
                (MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_EVENT_SOURCE),
            ),
        )
    }
    daily = []
    for index in range(days):
        day = start + timedelta(days=index)
        record = records.get(day)
        values = {} if record is None else record.values
        inputs, outputs = values.get(INPUT_TOKENS, 0), values.get(OUTPUT_TOKENS, 0)
        daily.append(
            DailyTokenUsage(
                day.isoformat(),
                inputs,
                outputs,
                inputs + outputs,
                0 if record is None else record.reported_calls,
                0 if record is None else record.incomplete_calls,
            )
        )
    input_tokens = sum(row.input_tokens for row in daily)
    output_tokens = sum(row.output_tokens for row in daily)
    if input_tokens + output_tokens > MAX_STAT_VALUE:
        raise ValueError("Token usage exceeds the displayable range.")
    return TokenUsageSummary(
        days,
        "UTC",
        start.isoformat(),
        today.isoformat(),
        input_tokens,
        output_tokens,
        input_tokens + output_tokens,
        sum(row.reported_calls for row in daily),
        sum(row.unreported_calls for row in daily),
        tuple(daily),
    )
