from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.models.provider_account_catalog import (
    ModelProviderAccountCatalogResult,
    list_model_provider_account_catalog_from_mounted_runtime,
)
from branespace.app.services.models.provider_options import (
    ModelProviderOptionsResult,
    list_model_provider_options_from_mounted_runtime,
)
from branespace.app.services.substrate_inspection.statistics.queries import read_token_usage
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.surfaces.http.features.models.contracts import (
    DailyTokenUsageProjection,
    ModelProviderAccountCatalogProjection,
    ModelProviderOptionProjection,
    ModelProviderOptionsProjection,
    ProviderAccountModelProjection,
    TokenUsageProjection,
)


class AppModelTokenUsageReader:
    def __init__(self, *, repository: NativeStatsRepository) -> None:
        if repository is None:
            raise TypeError("Token usage requires a supplied statistics repository.")
        self._repository = repository

    def read_usage(self, *, days: int) -> TokenUsageProjection:
        result = read_token_usage(self._repository, days=days)
        fields = asdict(result)
        fields["daily"] = tuple(DailyTokenUsageProjection(**row) for row in fields["daily"])
        return TokenUsageProjection(**fields)


class AppModelProviderOptionsReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime

    def list_options(
        self,
        *,
        provider_id: str,
        max_options: int,
        include_model_advice: bool = False,
    ) -> ModelProviderOptionsProjection:
        result = list_model_provider_options_from_mounted_runtime(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            provider_id=provider_id,
            max_options=max_options,
            include_model_advice=include_model_advice,
        )
        return model_provider_options_projection_from_result(result)


def model_provider_options_projection_from_result(
    result: ModelProviderOptionsResult,
) -> ModelProviderOptionsProjection:
    return ModelProviderOptionsProjection(
        state=result.state,
        reason=result.reason,
        requested_provider_id=result.requested_provider_id,
        provider_id=result.provider_id,
        provider_plugin_id=result.provider_plugin_id,
        capability_name=result.capability_name,
        provider_class=result.provider_class,
        data_egress_class=result.data_egress_class,
        connection_type_id=result.connection_type_id,
        provider_artifact_digest=result.provider_artifact_digest,
        options=tuple(
            ModelProviderOptionProjection(
                model_id=option.model_id,
                availability=option.availability,
                context_facts=option.context_facts,
                model_advice=option.model_advice.payload
                if option.model_advice is not None
                else None,
                vector_space_digest=(
                    None if option.vector_space is None else option.vector_space.digest
                ),
                vector_space_payload=(
                    None if option.vector_space is None else option.vector_space.payload
                ),
            )
            for option in result.options
        ),
    )


class AppModelProviderAccountCatalogReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime

    def list_account_models(
        self,
        *,
        provider_id: str,
        max_models: int,
    ) -> ModelProviderAccountCatalogProjection:
        result = list_model_provider_account_catalog_from_mounted_runtime(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            provider_id=provider_id,
            max_models=max_models,
        )
        return model_provider_account_catalog_projection_from_result(result)


def model_provider_account_catalog_projection_from_result(
    result: ModelProviderAccountCatalogResult,
) -> ModelProviderAccountCatalogProjection:
    return ModelProviderAccountCatalogProjection(
        state=result.state,
        reason=result.reason,
        requested_provider_id=result.requested_provider_id,
        provider_id=result.provider_id,
        provider_plugin_id=result.provider_plugin_id,
        capability_name=result.capability_name,
        provider_class=result.provider_class,
        data_egress_class=result.data_egress_class,
        connection_type_id=result.connection_type_id,
        provider_artifact_digest=result.provider_artifact_digest,
        models=tuple(
            ProviderAccountModelProjection(
                model_id=model.model_id,
                classification=model.classification,
                owned_by=model.owned_by,
                created_at=model.created_at,
                context_facts=model.context_facts,
            )
            for model in result.models
        ),
    )
