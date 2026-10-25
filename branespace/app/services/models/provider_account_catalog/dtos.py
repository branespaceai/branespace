from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.kernel.domain.model_context.budgets import ModelContextFacts

MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID = "model.provider_account_catalog.query.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID = "model.provider_account_catalog.v1"
MODEL_PROVIDER_ACCOUNT_CATALOG_READY = "ready"
MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE = "unavailable"
MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON = "model provider account catalog unavailable."
MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS = 256

MODEL_CATALOG_RECOMMENDED = "recommended"
MODEL_CATALOG_ADAPTER_SUPPORTED = "adapter_supported"
MODEL_CATALOG_ACCOUNT_AVAILABLE = "account_available"
MODEL_CATALOG_CLASSIFICATIONS = frozenset(
    (
        MODEL_CATALOG_RECOMMENDED,
        MODEL_CATALOG_ADAPTER_SUPPORTED,
        MODEL_CATALOG_ACCOUNT_AVAILABLE,
    )
)


class ModelProviderAccountCatalogError(RuntimeError):
    """Raised with a fixed reason when an account catalog cannot be trusted."""


@dataclass(frozen=True, slots=True)
class ModelProviderAccountCatalogQuery:
    schema_id: str
    max_models: int


@dataclass(frozen=True, slots=True)
class ProviderAccountModel:
    model_id: str
    classification: str
    owned_by: str | None
    created_at: int | None
    context_facts: ModelContextFacts | None = None


@dataclass(frozen=True, repr=False, slots=True)
class ModelProviderAccountCatalogResult:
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
    models: tuple[ProviderAccountModel, ...]
