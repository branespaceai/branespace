from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from branespace.kernel.domain.json_values import to_json_compatible
from branespace.surfaces.http.contracts.model_provider_options import (
    ModelProviderOptionsProjection,
)


class ModelProviderOptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model_id: str
    availability: str
    vector_space_digest: str | None
    vector_space: dict[str, Any] | None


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
    ) -> ModelProviderOptionsResponse:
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
