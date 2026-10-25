from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping
from functools import wraps
from typing import Any

from branespace.app.runtime.plugins import snapshot_imports as _runtime_snapshot_imports
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance as _RuntimeArtifactImportProvenance,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactModuleFinder as _RuntimeArtifactModuleFinder,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeEntrypointTargetImportError,
    runtime_entrypoint_target,
    runtime_import_scope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AgentRunMemoryAwareContractValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_composites import (
    ModelInferenceCompositeValidationError,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.services.capabilities.provider_contracts import (
    ProviderContractSidecarValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)

from ..facets.computer_facets import ComputerResourceResolverReference
from ..mounted.lifecycle import AppLifecycleHookHandlerReference
from .dtos import (
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    MemoryActiveGenerationPinResolverReference,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderAccountCatalogResolverReference,
    ModelProviderOptionsResolverReference,
    PluginRuntimeObservationResult,
    ProviderHandlerReference,
    require_non_empty,
    validate_app_lifecycle_signal,
)
from .registration import (
    _MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST as _MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST,
)
from .registration import RuntimeRegistrationContext as RuntimeRegistrationContext

_PLUGIN_RUNTIME_IMPORT_LOCK = _runtime_snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK


class RuntimeEntrypointImportError(RuntimeError):
    """Raised when a plugin runtime entrypoint cannot be resolved."""


class RuntimeEntrypointExecutionError(RuntimeError):
    """Raised with a fixed diagnostic when plugin entrypoint execution fails."""


class RuntimeRegistrationValidationError(RuntimeError):
    """Raised with a fixed diagnostic for registration-time contract failures."""


class RuntimeProviderValidationError(RuntimeError):
    """Raised when a loaded runtime contribution violates provider invariants."""


def record_plugin_runtime_observation(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission,
    plugin_id: str,
    hook_id: str,
    signal_name: str,
    kind: str,
    data: Mapping[str, Any] | None = None,
) -> PluginRuntimeObservationResult:
    if storage_provider is None or type(expected_history) is not CoreHistoryAdmission:
        raise TypeError("Runtime observation requires supplied storage and history.")
    normalized_plugin_id = require_non_empty("plugin_id", plugin_id)
    normalized_hook_id = require_non_empty("hook_id", hook_id)
    normalized_signal_name = validate_app_lifecycle_signal(signal_name)
    normalized_kind = require_non_empty("kind", kind)
    if data is None:
        observation_data: Mapping[str, Any] = {}
    elif not isinstance(data, Mapping):
        raise ValueError("data must be a JSON object.")
    else:
        observation_data = data
    payload = {
        "plugin_id": normalized_plugin_id,
        "hook_id": normalized_hook_id,
        "signal_name": normalized_signal_name,
        "kind": normalized_kind,
        "data": observation_data,
    }
    with storage_provider.session() as session, session.transaction() as scope:
        session.require_participants(scope)
        session.history.require_current(expected_history, scope=scope)
        event = session.events.append(
            event_type=PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
            actor_id=normalized_plugin_id,
            source=PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            payload=payload,
        )

    return PluginRuntimeObservationResult(
        event_id=event.id,
        sequence=event.sequence,
    )


def retained_handler_with_runtime_import_scope(
    handler: Callable[..., Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[..., Any]:
    if inspect.iscoroutinefunction(handler):

        @wraps(handler)
        async def invoke_async(*args: Any, **kwargs: Any) -> Any:
            with runtime_import_scope(
                module_name,
                manifest_path=manifest_path,
                runtime_artifact_snapshot=runtime_artifact_snapshot,
                retained_callable=handler,
            ):
                return await handler(*args, **kwargs)

        return invoke_async

    @wraps(handler)
    def invoke(*args: Any, **kwargs: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=handler,
        ):
            return handler(*args, **kwargs)

    return invoke


def retained_model_provider_options_resolver_with_runtime_import_scope(
    resolver: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[Any, Any], Any]:
    @wraps(resolver)
    def resolve(query: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=resolver,
        ):
            return resolver(query, context)

    return resolve


def retained_model_provider_account_catalog_resolver_with_runtime_import_scope(
    resolver: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[Any, Any], Any]:
    @wraps(resolver)
    def resolve(query: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=resolver,
        ):
            return resolver(query, context)

    return resolve


def retained_memory_active_generation_pin_resolver_with_runtime_import_scope(
    resolver: Callable[[Any, Any], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[Any, Any], Any]:
    @wraps(resolver)
    def resolve(query: Any, context: Any) -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=resolver,
        ):
            return resolver(query, context)

    return resolve


def retained_computer_resource_resolver_with_runtime_import_scope(
    resolver: Callable[[], Any],
    *,
    module_name: str,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Callable[[], Any]:
    @wraps(resolver)
    def resolve() -> Any:
        with runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
            retained_callable=resolver,
        ):
            return resolver()

    return resolve


def run_runtime_entrypoint(
    entrypoint: str,
    *,
    manifest_path: str,
    context: RuntimeRegistrationContext,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None = None,
) -> _RuntimeArtifactImportProvenance | None:
    try:
        target_scope = runtime_entrypoint_target(
            entrypoint,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=runtime_artifact_snapshot,
        )
        with target_scope as (target, artifact_finder):
            if runtime_artifact_snapshot is not None:
                if not isinstance(artifact_finder, _RuntimeArtifactModuleFinder):
                    raise RuntimeProviderValidationError(
                        "runtime entrypoint provenance is unavailable."
                    )
                _require_handler_origin(
                    target,
                    provenance=artifact_finder.provenance(),
                    handler_kind="runtime entrypoint",
                )
            try:
                target(context)
            except (
                AgentRunContractValidationError,
                AgentRunMemoryAwareContractValidationError,
                CapabilityRegistrationError,
                ModelInferenceCompositeValidationError,
                ProviderContractSidecarValidationError,
                RuntimeProviderValidationError,
            ) as exc:
                raise RuntimeRegistrationValidationError(
                    "python runtime registration failed validation."
                ) from exc
            except Exception as exc:
                raise RuntimeEntrypointExecutionError("python runtime entrypoint failed.") from exc
            return artifact_finder.provenance() if artifact_finder is not None else None
    except RuntimeEntrypointTargetImportError as exc:
        raise RuntimeEntrypointImportError(str(exc)) from exc


def _require_handler_origin(
    handler: Any,
    *,
    provenance: _RuntimeArtifactImportProvenance,
    handler_kind: str,
) -> None:
    if not provenance.contains_callable(handler):
        raise RuntimeProviderValidationError(
            f"{handler_kind} must originate from the loaded plugin runtime artifact."
        )


def runtime_handler_origin_error(
    *,
    provider_handlers: Iterable[ProviderHandlerReference],
    lifecycle_handlers: Iterable[AppLifecycleHookHandlerReference],
    model_provider_option_resolvers: Iterable[ModelProviderOptionsResolverReference] = (),
    agent_tool_provider_option_resolvers: Iterable[Any] = (),
    model_provider_account_catalog_resolvers: Iterable[
        ModelProviderAccountCatalogResolverReference
    ] = (),
    memory_active_generation_pin_resolvers: Iterable[
        MemoryActiveGenerationPinResolverReference
    ] = (),
    computer_resource_resolvers: Iterable[ComputerResourceResolverReference] = (),
    provenance: _RuntimeArtifactImportProvenance,
) -> str | None:
    try:
        for handler_ref in provider_handlers:
            _require_handler_origin(
                handler_ref.handler,
                provenance=provenance,
                handler_kind="provider handler",
            )
            if handler_ref.model_request_preparer is not None:
                _require_handler_origin(
                    handler_ref.model_request_preparer,
                    provenance=provenance,
                    handler_kind="model request preparer",
                )
        for handler_ref in lifecycle_handlers:
            _require_handler_origin(
                handler_ref.handler,
                provenance=provenance,
                handler_kind="app lifecycle handler",
            )
        for resolver_ref in model_provider_option_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="model provider options resolver",
            )
        for resolver_ref in agent_tool_provider_option_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="agent tool provider options resolver",
            )
        for resolver_ref in model_provider_account_catalog_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="model provider account catalog resolver",
            )
        for resolver_ref in memory_active_generation_pin_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="Memory active-generation pin resolver",
            )
        for resolver_ref in computer_resource_resolvers:
            _require_handler_origin(
                resolver_ref.resolver,
                provenance=provenance,
                handler_kind="computer resource resolver",
            )
    except RuntimeProviderValidationError as exc:
        return str(exc)
    return None


def typed_model_inference_authorities_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ModelInferenceProviderAuthorityDescriptor, ...], str | None]:
    authorities: list[ModelInferenceProviderAuthorityDescriptor] = []
    model_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if (
            provider.provider_plugin_id == context.plugin_id
            and provider.capability_name == MODEL_INFER_CAPABILITY_NAME
        ):
            model_providers_by_id.setdefault(provider.provider_id, []).append(provider)
    model_provider_ids = set(model_providers_by_id)
    seen_provider_ids: set[str] = set()
    for index, staged_authority in enumerate(context.model_inference_authorities):
        if type(staged_authority) is not ModelInferenceProviderAuthorityDescriptor:
            return (), malformed_model_inference_authority_detail(index, staged_authority)
        try:
            authority = ModelInferenceProviderAuthorityDescriptor(
                provider_id=object.__getattribute__(staged_authority, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_authority,
                    "provider_plugin_id",
                ),
                provider_class=object.__getattribute__(staged_authority, "provider_class"),
                data_egress_class=object.__getattribute__(
                    staged_authority,
                    "data_egress_class",
                ),
                connection_type_id=object.__getattribute__(
                    staged_authority,
                    "connection_type_id",
                ),
            )
            ModelInferenceAuthorityScope.from_parts(
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                provider_class=authority.provider_class,
                model_id="runtime-authority-validation",
                data_egress_class=authority.data_egress_class,
                connection_type_id=authority.connection_type_id,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), f"invalid model inference authority at index {index}: {exc}"
        if authority != staged_authority:
            return (), f"invalid model inference authority at index {index}."
        if authority.provider_plugin_id != context.plugin_id:
            return (), "model inference authority plugin id does not match loaded plugin"
        if len(model_providers_by_id.get(authority.provider_id, ())) != 1:
            return (), (
                "model inference authority has no unique matching model.infer provider: "
                f"{authority.provider_id}."
            )
        if authority.provider_id in seen_provider_ids:
            return (), (f"model inference authority is already declared: {authority.provider_id}.")
        seen_provider_ids.add(authority.provider_id)
        authorities.append(authority)
    missing_provider_ids = sorted(model_provider_ids - seen_provider_ids)
    if missing_provider_ids:
        return (), (
            "model.infer provider lacks a model inference authority declaration: "
            f"{missing_provider_ids[0]}."
        )
    return tuple(authorities), None


def typed_model_embedding_contributions_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[
    tuple[ModelEmbeddingProviderAuthorityDescriptor, ...],
    tuple[ModelProviderOptionsResolverReference, ...],
    str | None,
]:
    try:
        staged_authorities = context.model_embedding_authorities
        staged_option_resolvers = context.model_provider_option_resolvers
    except Exception:
        return (), (), "model embedding or provider options declarations could not be read"

    model_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    embedding_providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if provider.provider_plugin_id != context.plugin_id:
            continue
        if provider.capability_name in {
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_EMBED_CAPABILITY_NAME,
        }:
            model_providers_by_id.setdefault(provider.provider_id, []).append(provider)
        if provider.capability_name == MODEL_EMBED_CAPABILITY_NAME:
            embedding_providers_by_id.setdefault(provider.provider_id, []).append(provider)
    embedding_handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        if (
            handler.provider_plugin_id == context.plugin_id
            and handler.capability_name == MODEL_EMBED_CAPABILITY_NAME
        ):
            embedding_handlers_by_id.setdefault(handler.provider_id, []).append(handler)

    authorities: list[ModelEmbeddingProviderAuthorityDescriptor] = []
    authorities_by_provider_id: dict[str, ModelEmbeddingProviderAuthorityDescriptor] = {}
    for index, staged_authority in enumerate(staged_authorities):
        if type(staged_authority) is not ModelEmbeddingProviderAuthorityDescriptor:
            return (), (), malformed_model_embedding_authority_detail(index, staged_authority)
        try:
            authority = ModelEmbeddingProviderAuthorityDescriptor(
                provider_id=object.__getattribute__(staged_authority, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_authority,
                    "provider_plugin_id",
                ),
                provider_class=object.__getattribute__(staged_authority, "provider_class"),
                data_egress_class=object.__getattribute__(
                    staged_authority,
                    "data_egress_class",
                ),
                connection_type_id=object.__getattribute__(
                    staged_authority,
                    "connection_type_id",
                ),
            )
            ModelEmbeddingAuthorityScope.from_parts(
                provider_id=authority.provider_id,
                provider_plugin_id=authority.provider_plugin_id,
                provider_class=authority.provider_class,
                model_id="runtime-authority-validation",
                vector_space_digest=_MODEL_EMBED_RUNTIME_VALIDATION_VECTOR_SPACE_DIGEST,
                data_egress_class=authority.data_egress_class,
                connection_type_id=authority.connection_type_id,
            )
            if (
                authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
                or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
            ):
                raise ValueError(
                    "composite or delegated model embedding providers are not supported."
                )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid model embedding authority at index {index}: {exc}"
        if authority != staged_authority:
            return (), (), f"invalid model embedding authority at index {index}."
        if authority.provider_plugin_id != context.plugin_id:
            return (), (), "model embedding authority plugin id does not match loaded plugin"
        if len(embedding_providers_by_id.get(authority.provider_id, ())) != 1:
            return (
                (),
                (),
                (
                    "model embedding authority has no unique matching model.embed provider: "
                    f"{authority.provider_id}."
                ),
            )
        provider = embedding_providers_by_id[authority.provider_id][0]
        if provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
            return (
                (),
                (),
                (
                    "model embedding authority provider must be registered at high risk: "
                    f"{authority.provider_id}."
                ),
            )
        matching_handlers = embedding_handlers_by_id.get(authority.provider_id, ())
        if len(matching_handlers) != 1:
            return (
                (),
                (),
                (
                    "model embedding authority provider has no unique matching handler: "
                    f"{authority.provider_id}."
                ),
            )
        if not matching_handlers[0].accepts_context:
            return (
                (),
                (),
                (
                    "model embedding authority provider handler must accept context: "
                    f"{authority.provider_id}."
                ),
            )
        if authority.provider_id in authorities_by_provider_id:
            return (
                (),
                (),
                (f"model embedding authority is already declared: {authority.provider_id}."),
            )
        authorities_by_provider_id[authority.provider_id] = authority
        authorities.append(authority)

    option_resolvers: list[ModelProviderOptionsResolverReference] = []
    option_resolvers_by_provider_id: dict[str, ModelProviderOptionsResolverReference] = {}
    for index, staged_resolver in enumerate(staged_option_resolvers):
        if type(staged_resolver) is not ModelProviderOptionsResolverReference:
            return (
                (),
                (),
                malformed_model_provider_options_resolver_detail(
                    index,
                    staged_resolver,
                ),
            )
        try:
            resolver = ModelProviderOptionsResolverReference(
                provider_id=object.__getattribute__(staged_resolver, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_resolver,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(
                    staged_resolver,
                    "capability_name",
                ),
                resolver=object.__getattribute__(staged_resolver, "resolver"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (), f"invalid model provider options resolver at index {index}: {exc}"
        if (
            resolver.provider_id != object.__getattribute__(staged_resolver, "provider_id")
            or resolver.provider_plugin_id
            != object.__getattribute__(staged_resolver, "provider_plugin_id")
            or resolver.capability_name
            != object.__getattribute__(staged_resolver, "capability_name")
            or resolver.resolver is not object.__getattribute__(staged_resolver, "resolver")
        ):
            return (), (), f"invalid model provider options resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (
                (),
                (),
                ("model provider options resolver plugin id does not match loaded plugin"),
            )
        matching_providers = model_providers_by_id.get(resolver.provider_id, ())
        if len(matching_providers) != 1:
            return (
                (),
                (),
                (
                    "model provider options resolver has no unique matching model provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.capability_name != matching_providers[0].capability_name:
            return (
                (),
                (),
                (
                    "model provider options resolver capability does not match provider: "
                    f"{resolver.provider_id}."
                ),
            )
        if resolver.provider_id in option_resolvers_by_provider_id:
            return (
                (),
                (),
                (f"model provider options resolver is already declared: {resolver.provider_id}."),
            )
        option_resolvers_by_provider_id[resolver.provider_id] = resolver
        option_resolvers.append(resolver)

    embedding_provider_ids = set(embedding_providers_by_id)
    missing_authority_ids = sorted(embedding_provider_ids - set(authorities_by_provider_id))
    if missing_authority_ids:
        return (
            (),
            (),
            (
                "model.embed provider lacks a model embedding authority declaration: "
                f"{missing_authority_ids[0]}."
            ),
        )
    missing_resolver_ids = sorted(embedding_provider_ids - set(option_resolvers_by_provider_id))
    if missing_resolver_ids:
        return (
            (),
            (),
            (
                "model.embed provider lacks a model provider options resolver: "
                f"{missing_resolver_ids[0]}."
            ),
        )
    return tuple(authorities), tuple(option_resolvers), None


def typed_model_provider_account_catalog_resolvers_from_context(
    context: RuntimeRegistrationContext,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[tuple[ModelProviderAccountCatalogResolverReference, ...], str | None]:
    try:
        staged_resolvers = context.model_provider_account_catalog_resolvers
    except Exception:
        return (), "model provider account catalog declarations could not be read"

    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in providers:
        if provider.provider_plugin_id == context.plugin_id and provider.capability_name in {
            MODEL_INFER_CAPABILITY_NAME,
            MODEL_EMBED_CAPABILITY_NAME,
        }:
            providers_by_id.setdefault(provider.provider_id, []).append(provider)

    resolvers: list[ModelProviderAccountCatalogResolverReference] = []
    seen_provider_ids: set[str] = set()
    for index, staged_resolver in enumerate(staged_resolvers):
        if type(staged_resolver) is not ModelProviderAccountCatalogResolverReference:
            return (), (
                "malformed model provider account catalog resolver at index "
                f"{index}: expected ModelProviderAccountCatalogResolverReference, "
                f"got {type(staged_resolver).__name__}"
            )
        try:
            resolver = ModelProviderAccountCatalogResolverReference(
                provider_id=object.__getattribute__(staged_resolver, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    staged_resolver,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(staged_resolver, "capability_name"),
                resolver=object.__getattribute__(staged_resolver, "resolver"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return (), (f"invalid model provider account catalog resolver at index {index}: {exc}")
        if resolver != staged_resolver or resolver.resolver is not object.__getattribute__(
            staged_resolver, "resolver"
        ):
            return (), f"invalid model provider account catalog resolver at index {index}."
        if resolver.provider_plugin_id != context.plugin_id:
            return (), "model provider account catalog plugin id does not match loaded plugin"
        matching = providers_by_id.get(resolver.provider_id, ())
        if len(matching) != 1 or resolver.capability_name != matching[0].capability_name:
            return (), (
                "model provider account catalog has no exact matching model provider: "
                f"{resolver.provider_id}."
            )
        if resolver.provider_id in seen_provider_ids:
            return (), (
                f"model provider account catalog is already declared: {resolver.provider_id}."
            )
        seen_provider_ids.add(resolver.provider_id)
        resolvers.append(resolver)
    return tuple(resolvers), None


def validate_model_inference_composite_authority_contract(
    *,
    authorities: Iterable[ModelInferenceProviderAuthorityDescriptor],
    requirements: Iterable[ModelInferenceDownstreamProviderRequirementDescriptor],
) -> str | None:
    authorities = tuple(authorities)
    requirements = tuple(requirements)
    authorities_by_provider_id = {authority.provider_id: authority for authority in authorities}
    requirement_provider_ids = {requirement.provider_id for requirement in requirements}

    for requirement in requirements:
        authority = authorities_by_provider_id.get(requirement.provider_id)
        if authority is None:
            return (
                "model inference downstream requirement provider has no authority "
                f"declaration: {requirement.provider_id}."
            )
        if (
            authority.provider_class != PROVIDER_CLASS_COMPOSITE_MODEL
            or authority.data_egress_class != DATA_EGRESS_CLASS_DELEGATED
            or authority.connection_type_id is not None
        ):
            return (
                "composite model provider authority must be composite_model/delegated "
                f"without a primary connection type: {requirement.provider_id}."
            )

    for authority in authorities:
        is_composite = (
            authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
            or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
        )
        if is_composite and authority.provider_id not in requirement_provider_ids:
            return (
                "composite model provider authority lacks a downstream requirement: "
                f"{authority.provider_id}."
            )
    return None


def malformed_model_inference_authority_detail(index: int, authority: Any) -> str:
    return (
        "malformed model inference authority at index "
        f"{index}: expected ModelInferenceProviderAuthorityDescriptor, "
        f"got {type(authority).__name__}"
    )


def malformed_model_embedding_authority_detail(index: int, authority: Any) -> str:
    return (
        "malformed model embedding authority at index "
        f"{index}: expected ModelEmbeddingProviderAuthorityDescriptor, "
        f"got {type(authority).__name__}"
    )


def malformed_model_provider_options_resolver_detail(index: int, resolver: Any) -> str:
    return (
        "malformed model provider options resolver at index "
        f"{index}: expected ModelProviderOptionsResolverReference, "
        f"got {type(resolver).__name__}"
    )
