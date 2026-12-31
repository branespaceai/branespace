from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionDefinitionReview
from branespace.kernel.domain.model_context.budgets import ModelContextFacts

MODEL_PROVIDER_OPTIONS_SCHEMA_ID = "model.provider_options.v1"
MODEL_PROVIDER_OPTIONS_READY = "ready"
MODEL_PROVIDER_OPTIONS_UNAVAILABLE = "unavailable"
MODEL_PROVIDER_OPTION_AVAILABLE = "available"
MODEL_PROVIDER_OPTION_UNAVAILABLE = "unavailable"
MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON = "model provider options unavailable."
MODEL_PROVIDER_OPTIONS_MAX_OPTIONS = 256


class ModelProviderOptionsError(RuntimeError):
    """Raised with a fixed reason when exact provider options cannot be trusted."""


class ModelProviderConnectionReviewNeeded(ModelProviderOptionsError):
    def __init__(self, review: ConnectionDefinitionReview) -> None:
        super().__init__(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        self.review = review


@dataclass(frozen=True, slots=True)
class ModelProviderOptionsQuery:
    requested_model_id: str | None
    max_options: int
    include_input_support: bool = False
    include_model_advice: bool = False


@dataclass(frozen=True, slots=True)
class ModelAdvice:
    """Transient estimates from discovery, never authority or context limits."""

    parameter_count: int | None
    memory_fit: str
    supports_thinking: bool | None = None

    def __post_init__(self) -> None:
        count = self.parameter_count
        if count is not None and (type(count) is not int or not 1 <= count <= 2**53 - 1):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if type(self.memory_fit) is not str or self.memory_fit not in {
            "estimated",
            "tight",
            "unknown",
            "loaded",
            "accelerated",
        }:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if self.supports_thinking is not None and type(self.supports_thinking) is not bool:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    @property
    def payload(self) -> dict[str, int | str | bool | None]:
        fields = asdict(self)
        if self.supports_thinking is None:
            del fields["supports_thinking"]
        return fields


@dataclass(frozen=True, repr=False, slots=True)
class ModelProviderOption:
    schema_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    provider_artifact_digest: str
    model_id: str
    availability: str
    vector_space: Any | None
    context_facts: ModelContextFacts | None = None
    supports_image_input: bool | None = field(default=None, compare=False)
    model_advice: ModelAdvice | None = field(default=None, compare=False)

    def binding_observation(self) -> dict[str, Any]:
        """Preserve the v1 tool-binding identity across display-only evidence changes."""
        facts = asdict(self)
        del facts["supports_image_input"]
        del facts["model_advice"]
        return facts


@dataclass(frozen=True, repr=False, slots=True)
class ModelProviderOptionsResult:
    app_home: Path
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
    options: tuple[ModelProviderOption, ...]
