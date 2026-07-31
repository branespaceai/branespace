from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ModelProviderOptionProjection:
    model_id: str
    availability: str
    vector_space_digest: str | None
    vector_space_payload: Mapping[str, Any] | None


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
    ) -> ModelProviderOptionsProjection:
        raise NotImplementedError
