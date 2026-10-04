"""Core-owned meanings for optional, content-free native statistics."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Any

NATIVE_STATS_EVENT_TYPE = "kernel.native_stats.recorded"
NATIVE_STATS_EVENT_SOURCE = "kernel.native_stats"
INPUT_TOKENS = "ai.tokens.input"
OUTPUT_TOKENS = "ai.tokens.output"
MAX_STAT_VALUE = 2**53 - 1


@dataclass(frozen=True)
class NativeMetricDefinition:
    metric_id: str
    label: str
    unit: str
    numeric_kind: str
    capabilities: frozenset[str]


NATIVE_METRICS: Mapping[str, NativeMetricDefinition] = MappingProxyType(
    {
        metric_id: NativeMetricDefinition(
            metric_id,
            label,
            "tokens",
            "integer",
            frozenset({"model.infer", "model.embed"}),
        )
        for metric_id, label in ((INPUT_TOKENS, "Input tokens"), (OUTPUT_TOKENS, "Output tokens"))
    }
)


def validate_native_metrics(metrics: Mapping[str, Any], capability: str) -> Mapping[str, int]:
    if not isinstance(metrics, Mapping) or not 1 <= len(metrics) <= len(NATIVE_METRICS):
        raise ValueError("Invalid native statistics.")
    values = {}
    for metric_id, value in metrics.items():
        definition = NATIVE_METRICS.get(metric_id)
        if definition is None or capability not in definition.capabilities:
            raise ValueError("Native statistic is not admitted for this capability.")
        if type(value) is not int or not 0 <= value <= MAX_STAT_VALUE:
            raise ValueError("Invalid native statistic value.")
        if capability == "model.embed" and metric_id == OUTPUT_TOKENS and value != 0:
            raise ValueError("Embeddings do not generate text tokens.")
        values[metric_id] = value
    if sum(values.values()) > MAX_STAT_VALUE:
        raise ValueError("Native statistic total is outside the exact numeric range.")
    return MappingProxyType(values)


@dataclass(frozen=True)
class NativeStatsObservation:
    invocation_id: str
    caller_plugin_id: str
    capability_name: str
    provider_id: str
    provider_plugin_id: str
    metrics: Mapping[str, int]

    def __post_init__(self) -> None:
        for value in (
            self.invocation_id,
            self.caller_plugin_id,
            self.capability_name,
            self.provider_id,
            self.provider_plugin_id,
        ):
            if type(value) is not str or not value or value != value.strip() or len(value) > 255:
                raise ValueError("Invalid native statistics identity.")
        object.__setattr__(
            self, "metrics", validate_native_metrics(self.metrics, self.capability_name)
        )

    @property
    def payload(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "invocation_id": self.invocation_id,
            "caller_plugin_id": self.caller_plugin_id,
            "capability_name": self.capability_name,
            "provider_id": self.provider_id,
            "provider_plugin_id": self.provider_plugin_id,
            "metrics": dict(self.metrics),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> NativeStatsObservation:
        fields = {
            "invocation_id",
            "caller_plugin_id",
            "capability_name",
            "provider_id",
            "provider_plugin_id",
            "metrics",
        }
        if (
            set(payload) != fields | {"schema_version"}
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
        ):
            raise ValueError("Invalid native statistics observation.")
        return cls(**{key: payload[key] for key in fields})


@dataclass(frozen=True)
class NativeStatsDay:
    day: date
    values: Mapping[str, int]
    reported_calls: int
    incomplete_calls: int


@dataclass(frozen=True)
class AgentRunStatsScope:
    invocation_id: str
    job_id: str
    run_id: str


@dataclass(frozen=True)
class NativeStatsAggregate:
    values: Mapping[str, int]
    attempted_calls: int
    reported_calls: int
    incomplete_calls: int


@dataclass(frozen=True)
class AgentRunTokenUsage:
    """Reported model tokens; partial sums are lower bounds, never estimates."""

    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    model_calls: int
    reported_calls: int
    unreported_calls: int
