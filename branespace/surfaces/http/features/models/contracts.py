from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from branespace.kernel.domain.model_context.budgets import ModelContextFacts


@dataclass(frozen=True)
class DailyTokenUsageProjection:
    date: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    reported_calls: int
    unreported_calls: int


@dataclass(frozen=True)
class TokenUsageProjection:
    days: int
    timezone: str
    start_date: str
    end_date: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    reported_calls: int
    unreported_calls: int
    daily: tuple[DailyTokenUsageProjection, ...]


class ModelTokenUsageReader(Protocol):
    def read_usage(self, *, days: int) -> TokenUsageProjection: ...


@dataclass(frozen=True, slots=True)
class ModelProviderOptionProjection:
    model_id: str
    availability: str
    vector_space_digest: str | None
    vector_space_payload: Mapping[str, Any] | None
    context_facts: ModelContextFacts | None = None
    model_advice: dict[str, int | str | bool | None] | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class ModelProviderOptionsProjection:
    state: str
    reason: str | None
    requested_provider_id: str
    provider_id: str | None
    provider_plugin_id: str | None
    capability_name: str | None
    provider_class: str | None
    data_egress_class: str | None
    connection_type_id: str | None
    provider_artifact_digest: str | None
    options: tuple[ModelProviderOptionProjection, ...]


class ModelProviderOptionsReader(Protocol):
    def list_options(
        self,
        *,
        provider_id: str,
        max_options: int,
        include_model_advice: bool = False,
    ) -> ModelProviderOptionsProjection:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class ProviderAccountModelProjection:
    model_id: str
    classification: str
    owned_by: str | None
    created_at: int | None
    context_facts: ModelContextFacts | None = None


@dataclass(frozen=True, slots=True)
class ModelProviderAccountCatalogProjection:
    state: str
    reason: str | None
    requested_provider_id: str
    provider_id: str | None
    provider_plugin_id: str | None
    capability_name: str | None
    provider_class: str | None
    data_egress_class: str | None
    connection_type_id: str | None
    provider_artifact_digest: str | None
    models: tuple[ProviderAccountModelProjection, ...]


class ModelProviderAccountCatalogReader(Protocol):
    def list_account_models(
        self,
        *,
        provider_id: str,
        max_models: int,
    ) -> ModelProviderAccountCatalogProjection:
        raise NotImplementedError
