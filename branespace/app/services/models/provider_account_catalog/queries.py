from __future__ import annotations

import inspect
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.capabilities.invocations.results import (
    provider_payload_contains_revealed_secret,
)
from branespace.app.services.governance.connection_context import (
    ProviderAccountCatalogContext,
)
from branespace.app.services.models.provider_options.queries import (
    _exact_activation,
    _exact_model_authority,
    _require_identifier,
    _validated_provider_sidecars,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.model_context.metadata import parse_model_context_facts
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from .dtos import (
    MODEL_CATALOG_CLASSIFICATIONS,
    MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS,
    MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID,
    MODEL_PROVIDER_ACCOUNT_CATALOG_READY,
    MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID,
    MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE,
    MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
    ModelProviderAccountCatalogError,
    ModelProviderAccountCatalogQuery,
    ModelProviderAccountCatalogResult,
    ProviderAccountModel,
)

_CATALOG_ENVELOPE_FIELDS = frozenset(("schema_id", "provider_id", "capability_name", "models"))
_CATALOG_MODEL_FIELDS = frozenset(("model_id", "classification", "owned_by", "created_at"))
_MODEL_CAPABILITIES = frozenset((MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME))
_CLASSIFICATION_ORDER = {
    "recommended": 0,
    "adapter_supported": 1,
    "account_available": 2,
}


@dataclass(frozen=True, slots=True)
class _SelectedCatalogProvider:
    provider: ActiveCapabilityProviderDescriptor
    resolver: ModelProviderAccountCatalogResolverReference
    authority: ModelInferenceProviderAuthorityDescriptor | ModelEmbeddingProviderAuthorityDescriptor
    activation: ActivatedPluginManifestDigest
    sidecars: tuple[ProviderContractSidecarResult, ...]
    handler: ProviderHandlerReference


def list_model_provider_account_catalog_from_mounted_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    max_models: int = MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS,
    vault: SecretVault | None = None,
    _connection_record_validator=None,
) -> ModelProviderAccountCatalogResult:
    """Return one transient account-visible model catalog from the mounted runtime."""

    app_home = resolve_home(home)
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    selected: _SelectedCatalogProvider | None = None
    normalized_provider_id: str | None = None
    try:
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_max_models = _require_max_models(max_models)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        runtime_snapshot = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if runtime_snapshot is None or runtime_snapshot is not mounted_runtime.loading_result:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        selected = _select_catalog_provider(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        publication = runtime_snapshot._publication_metadata
        if publication is None or publication.home != app_home:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        return _query_catalog_provider(
            storage_provider=publication.storage_provider,
            app_home=app_home,
            plugin_source_roots=source_roots,
            selected=selected,
            max_models=normalized_max_models,
            vault=vault,
            connection_record_validator=_connection_record_validator,
        )
    except Exception:
        return _unavailable_result(
            app_home=app_home,
            provider_id=normalized_provider_id,
            selected=selected,
        )


def _select_catalog_provider(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> _SelectedCatalogProvider:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    if runtime_admission_unavailable_reason(runtime_snapshot, caller_plugin_id=None) is not None:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    registry = runtime_snapshot.active_capabilities
    if not registry.sealed:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    providers = tuple(
        candidate for candidate in registry.descriptors() if candidate.provider_id == provider_id
    )
    if len(providers) != 1 or type(providers[0]) is not ActiveCapabilityProviderDescriptor:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    provider = providers[0]
    exact_provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
    if provider != exact_provider or provider.capability_name not in _MODEL_CAPABILITIES:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=provider.provider_plugin_id,
        )
        is not None
    ):
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)

    resolvers = tuple(
        candidate
        for candidate in runtime_snapshot.model_provider_account_catalog_resolvers
        if candidate.provider_id == provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
        and candidate.capability_name == provider.capability_name
    )
    if (
        len(resolvers) != 1
        or type(resolvers[0]) is not ModelProviderAccountCatalogResolverReference
    ):
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    resolver = resolvers[0]
    exact_resolver = ModelProviderAccountCatalogResolverReference(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        resolver=resolver.resolver,
    )
    if (
        resolver.provider_id != exact_resolver.provider_id
        or resolver.provider_plugin_id != exact_resolver.provider_plugin_id
        or resolver.capability_name != exact_resolver.capability_name
        or resolver.resolver is not exact_resolver.resolver
    ):
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)

    handlers = tuple(
        candidate
        for candidate in runtime_snapshot.provider_handlers
        if candidate.provider_id == provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
        and candidate.capability_name == provider.capability_name
    )
    if len(handlers) != 1 or type(handlers[0]) is not ProviderHandlerReference:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)

    try:
        authority = _exact_model_authority(
            runtime_snapshot,
            provider_id=provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
        )
        activation = _exact_activation(
            runtime_snapshot,
            plugin_id=provider.provider_plugin_id,
        )
        sidecars = _validated_provider_sidecars(
            runtime_snapshot,
            provider=provider,
            activation=activation,
        )
    except Exception:
        raise ModelProviderAccountCatalogError(
            MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
        ) from None
    if authority.connection_type_id is None or activation.runtime_artifact_revision is None:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    return _SelectedCatalogProvider(
        provider=exact_provider,
        resolver=exact_resolver,
        authority=authority,
        activation=activation,
        sidecars=sidecars,
        handler=handlers[0],
    )


def _query_catalog_provider(
    *,
    storage_provider,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    selected: _SelectedCatalogProvider,
    max_models: int,
    vault: SecretVault | None,
    connection_record_validator=None,
) -> ModelProviderAccountCatalogResult:
    provider = selected.provider
    authority = selected.authority
    artifact_digest = selected.activation.runtime_artifact_revision
    if authority.connection_type_id is None or artifact_digest is None:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)

    revealed_secret_values: set[str] = set()

    def record_revealed_secret(raw_value: str) -> None:
        revealed_secret_values.add(raw_value)

    context = ProviderAccountCatalogContext(
        storage_provider=storage_provider,
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        selected_provider_id=provider.provider_id,
        selected_provider_plugin_id=provider.provider_plugin_id,
        bound_connection_type_id=authority.connection_type_id,
        vault=vault if vault is not None else default_secret_vault_registry(),
        secret_value_recorder=record_revealed_secret,
        connection_record_validator=connection_record_validator,
    )
    query = ModelProviderAccountCatalogQuery(
        schema_id=MODEL_PROVIDER_ACCOUNT_CATALOG_QUERY_SCHEMA_ID,
        max_models=max_models,
    )
    try:
        raw_result = selected.resolver.resolve(query, context)
        if (
            inspect.isawaitable(raw_result)
            or inspect.isgenerator(raw_result)
            or inspect.isasyncgen(raw_result)
        ):
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        if provider_payload_contains_revealed_secret(
            raw_result,
            revealed_secret_values=frozenset(revealed_secret_values),
        ):
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        models = _validated_catalog_models(
            raw_result,
            provider=provider,
            max_models=max_models,
        )
    except Exception:
        raise ModelProviderAccountCatalogError(
            MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
        ) from None
    finally:
        context._invalidate_operation_scope()

    return ModelProviderAccountCatalogResult(
        app_home=app_home,
        state=MODEL_PROVIDER_ACCOUNT_CATALOG_READY,
        reason=None,
        requested_provider_id=provider.provider_id,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        provider_artifact_digest=artifact_digest,
        models=models,
    )


def _validated_catalog_models(
    raw_result: Any,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    max_models: int,
) -> tuple[ProviderAccountModel, ...]:
    if (
        type(raw_result) is not dict
        or any(type(key) is not str for key in raw_result)
        or set(raw_result) != _CATALOG_ENVELOPE_FIELDS
        or type(raw_result["schema_id"]) is not str
        or raw_result["schema_id"] != MODEL_PROVIDER_ACCOUNT_CATALOG_SCHEMA_ID
        or type(raw_result["provider_id"]) is not str
        or raw_result["provider_id"] != provider.provider_id
        or type(raw_result["capability_name"]) is not str
        or raw_result["capability_name"] != provider.capability_name
    ):
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    raw_models = raw_result["models"]
    if type(raw_models) not in {list, tuple} or len(raw_models) > max_models:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)

    models: list[ProviderAccountModel] = []
    seen_model_ids: set[str] = set()
    for raw_model in raw_models:
        if (
            type(raw_model) is not dict
            or any(type(key) is not str for key in raw_model)
            or set(raw_model) - {"context_facts"} != _CATALOG_MODEL_FIELDS
        ):
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        model_id = _require_identifier("model_id", raw_model["model_id"])
        if model_id in seen_model_ids:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        seen_model_ids.add(model_id)
        classification = raw_model["classification"]
        if type(classification) is not str or classification not in MODEL_CATALOG_CLASSIFICATIONS:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        owned_by = raw_model["owned_by"]
        if owned_by is not None:
            owned_by = _require_identifier("owned_by", owned_by)
        created_at = raw_model["created_at"]
        if created_at is not None and (
            type(created_at) is not int or created_at < 0 or created_at > 9_999_999_999
        ):
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            )
        try:
            context_facts = parse_model_context_facts(raw_model.get("context_facts"))
        except ValueError:
            raise ModelProviderAccountCatalogError(
                MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON
            ) from None
        models.append(
            ProviderAccountModel(
                model_id=model_id,
                classification=classification,
                owned_by=owned_by,
                created_at=created_at,
                context_facts=context_facts,
            )
        )
    return tuple(
        sorted(
            models,
            key=lambda model: (
                _CLASSIFICATION_ORDER[model.classification],
                model.model_id,
            ),
        )
    )


def _require_max_models(value: Any) -> int:
    if type(value) is not int or value < 1 or value > MODEL_PROVIDER_ACCOUNT_CATALOG_MAX_MODELS:
        raise ModelProviderAccountCatalogError(MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON)
    return value


def _unavailable_result(
    *,
    app_home: Path,
    provider_id: str | None,
    selected: _SelectedCatalogProvider | None,
) -> ModelProviderAccountCatalogResult:
    provider = None if selected is None else selected.provider
    authority = None if selected is None else selected.authority
    activation = None if selected is None else selected.activation
    return ModelProviderAccountCatalogResult(
        app_home=app_home,
        state=MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE,
        reason=MODEL_PROVIDER_ACCOUNT_CATALOG_UNAVAILABLE_REASON,
        requested_provider_id=(provider_id if type(provider_id) is str else "unavailable"),
        provider_id=None if provider is None else provider.provider_id,
        provider_plugin_id=None if provider is None else provider.provider_plugin_id,
        capability_name=None if provider is None else provider.capability_name,
        provider_class=None if authority is None else authority.provider_class,
        data_egress_class=None if authority is None else authority.data_egress_class,
        connection_type_id=None if authority is None else authority.connection_type_id,
        provider_artifact_digest=(
            None if activation is None else activation.runtime_artifact_revision
        ),
        models=(),
    )
