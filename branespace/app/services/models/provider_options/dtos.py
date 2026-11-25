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

    def binding_observation(self) -> dict[str, Any]:
        """Preserve the v1 tool-binding identity across display-only evidence changes."""
        facts = asdict(self)
        del facts["supports_image_input"]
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
