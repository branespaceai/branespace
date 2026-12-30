from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.models.contracts import (
    ModelProviderAccountCatalogProjection,
    ModelProviderOptionsProjection,
)


class ModelContextFactsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: str
    model_revision: str | None
    context_window_tokens: int | None
    runtime_context_tokens: int | None
    input_token_limit: int | None
    output_token_limit: int | None
    requires_runtime_allocation: bool


class ModelAdviceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    parameter_count: int | None = Field(ge=1, le=2**53 - 1)
    memory_fit: Literal["estimated", "tight", "unknown", "loaded", "accelerated"]
    supports_thinking: bool | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("supports_thinking")
    @classmethod
    def require_boolean_when_present(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("supports_thinking must be boolean when present.")
        return value


class ModelProviderOptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model_id: str
    availability: str
    vector_space_digest: str | None
    vector_space: dict[str, Any] | None
    context_facts: ModelContextFactsResponse | None
    model_advice: ModelAdviceResponse | None = Field(default=None, exclude_if=lambda v: v is None)


class ModelProviderOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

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
    options: list[ModelProviderOptionResponse]

    @classmethod
    def from_projection(
        cls,
        projection: ModelProviderOptionsProjection,
        *,
        include_model_advice: bool = False,
    ) -> ModelProviderOptionsResponse:
        if include_model_advice:
            for option in projection.options:
                if option.model_advice is not None and (
                    projection.capability_name != "model.infer"
                    or projection.provider_class != "local_runtime"
                    or projection.data_egress_class != "local_process"
                    or option.availability != "available"
                    or option.context_facts is None
                    or not option.context_facts.model_revision
                ):
                    raise ValueError("model advice requires an available local inference revision.")
        return cls(
            state=projection.state,
            reason=projection.reason,
            requested_provider_id=projection.requested_provider_id,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            capability_name=projection.capability_name,
            provider_class=projection.provider_class,
            data_egress_class=projection.data_egress_class,
            connection_type_id=projection.connection_type_id,
            provider_artifact_digest=projection.provider_artifact_digest,
            options=[
                ModelProviderOptionResponse(
                    model_id=option.model_id,
                    availability=option.availability,
                    model_advice=option.model_advice if include_model_advice else None,
                    context_facts=(
                        None
                        if option.context_facts is None
                        else ModelContextFactsResponse(**asdict(option.context_facts))
                    ),
                    vector_space_digest=option.vector_space_digest,
                    vector_space=(
                        None
                        if option.vector_space_payload is None
                        else plain_vector_space(option.vector_space_payload)
                    ),
                )
                for option in projection.options
            ],
        )


def plain_vector_space(value: Any) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, dict):
        raise ValueError("model vector space must be a JSON object.")
    return compatible


class ModelProviderAccountCatalogRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    max_models: int = Field(default=256, ge=1, le=256)


class ProviderAccountModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model_id: str
    classification: str
    owned_by: str | None
    created_at: int | None
    context_facts: ModelContextFactsResponse | None


class ModelProviderAccountCatalogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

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
    models: list[ProviderAccountModelResponse]

    @classmethod
    def from_projection(
        cls,
        projection: ModelProviderAccountCatalogProjection,
    ) -> ModelProviderAccountCatalogResponse:
        return cls(
            state=projection.state,
            reason=projection.reason,
            requested_provider_id=projection.requested_provider_id,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            capability_name=projection.capability_name,
            provider_class=projection.provider_class,
            data_egress_class=projection.data_egress_class,
            connection_type_id=projection.connection_type_id,
            provider_artifact_digest=projection.provider_artifact_digest,
            models=[
                ProviderAccountModelResponse(
                    model_id=model.model_id,
                    classification=model.classification,
                    owned_by=model.owned_by,
                    created_at=model.created_at,
                    context_facts=(
                        None
                        if model.context_facts is None
                        else ModelContextFactsResponse(**asdict(model.context_facts))
                    ),
                )
                for model in projection.models
            ],
        )
