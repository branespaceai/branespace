from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelEmbeddingProviderAuthorityDescriptor,
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _MountedRuntimeNamespaceChanged,
    _MountedRuntimeParticipantChanged,
)
from branespace.app.services.governance.connection_context import (
    ModelProviderOptionsContext,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionDefinitionReview
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.model_context.metadata import parse_model_context_facts
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingContractValidationError,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistryError,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery

from .dtos import (
    MODEL_PROVIDER_OPTION_AVAILABLE,
    MODEL_PROVIDER_OPTION_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    MODEL_PROVIDER_OPTIONS_READY,
    MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
    ModelProviderConnectionReviewNeeded,
    ModelProviderOption,
    ModelProviderOptionsError,
    ModelProviderOptionsQuery,
    ModelProviderOptionsResult,
)
from .embedding_metadata import resolve_embedding_vector_space
from .storage import (
    captured_model_provider,
    model_options_inputs,
    model_options_storage,
    model_options_storage_scope,
)
from .storage import (
    published_model_inputs as _published_model_inputs,
)

_MODEL_PROVIDER_OPTION_FIELDS = frozenset(("model_id", "availability", "resolved_target"))
_INFERENCE_OPTION_INPUT_FIELDS = _MODEL_PROVIDER_OPTION_FIELDS | {"supports_image_input"}
_MODEL_PROVIDER_OPTIONS_ENVELOPE_FIELDS = frozenset(
    ("schema_id", "provider_id", "capability_name", "options")
)
_MODEL_CAPABILITIES = frozenset((MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME))
_MAX_IDENTIFIER_CHARACTERS = 255
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE = "available"
MODEL_PROVIDER_OPTION_INSPECTION_REJECTED = "rejected"
MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE = "unavailable"


class _RequestedModelOptionSubstitutedError(ModelProviderOptionsError):
    """Trusted options returned a different model for one exact request."""


@dataclass(frozen=True, repr=False, slots=True)
class ModelProviderOptionInspection:
    """Tri-state trusted evidence for one exact desired model target."""

    state: str
    option: ModelProviderOption | None

    def __post_init__(self) -> None:
        if type(self.state) is not str or self.state not in {
            MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE,
            MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
            MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE,
        }:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if self.state == MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE:
            if type(self.option) is not ModelProviderOption:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        elif self.option is not None:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True)
class _SelectedModelProvider:
    provider: ActiveCapabilityProviderDescriptor
    resolver: ModelProviderOptionsResolverReference
    authority: ModelInferenceProviderAuthorityDescriptor | ModelEmbeddingProviderAuthorityDescriptor
    activation: ActivatedPluginManifestDigest
    sidecars: tuple[ProviderContractSidecarResult, ...]
    provider_artifact_digest: str


def list_model_provider_options(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    provider_id: str,
    max_options: int = MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    storage_provider=None,
) -> ModelProviderOptionsResult:
    """Return one bounded, transient options view for an exact active provider."""

    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    selected: _SelectedModelProvider | None = None
    normalized_provider_id: str | None = None
    try:
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_max_options = _require_max_options(max_options)
        with model_options_storage_scope(app_home, storage_provider) as provider:
            runtime_snapshot = load_plugin_runtime_providers(
                storage_provider=provider,
                home=app_home,
                plugin_source_roots=source_roots,
            )
            selected = _select_model_provider(
                runtime_snapshot,
                provider_id=normalized_provider_id,
            )
            return _query_selected_model_provider_options(
                app_home=app_home,
                plugin_source_roots=source_roots,
                selected=selected,
                requested_model_id=None,
                max_options=normalized_max_options,
                **model_options_inputs(app_home, runtime_snapshot, provider),
            )
    except Exception:
        return _unavailable_result(
            app_home=app_home,
            provider_id=normalized_provider_id,
            selected=selected,
        )


def list_model_provider_options_from_mounted_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    provider_id: str,
    max_options: int = MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    storage_provider=None,
) -> ModelProviderOptionsResult:
    """Return options from one exact mounted host runtime generation."""

    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    selected: _SelectedModelProvider | None = None
    normalized_provider_id: str | None = None
    try:
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_max_options = _require_max_options(max_options)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        runtime_snapshot = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if runtime_snapshot is None or runtime_snapshot is not mounted_runtime.loading_result:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        selected = _select_model_provider(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        return _query_selected_model_provider_options(
            app_home=app_home,
            plugin_source_roots=source_roots,
            selected=selected,
            requested_model_id=None,
            max_options=normalized_max_options,
            **model_options_inputs(
                app_home,
                runtime_snapshot,
                storage_provider,
                **_published_model_inputs(
                    app_home,
                    source_roots,
                    runtime_snapshot,
                    selected,
                    mounted_runtime=mounted_runtime,
                ),
            ),
        )
    except Exception:
        return _unavailable_result(
            app_home=app_home,
            provider_id=normalized_provider_id,
            selected=selected,
        )


def resolve_model_provider_option(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_id: str,
    model_id: str,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
    _mounted_runtime: MountedPluginRuntime | None = None,
    storage_provider=None,
    _before_current_read=None,
    _after_current_read=None,
) -> ModelProviderOption:
    """Resolve one exact provider/model option from an already loaded runtime."""

    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    normalized_provider_id = _require_identifier("provider_id", provider_id)
    normalized_model_id = _require_identifier("model_id", model_id)
    try:
        selected = _select_model_provider(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        result = _query_selected_model_provider_options(
            app_home=app_home,
            plugin_source_roots=source_roots,
            selected=selected,
            requested_model_id=normalized_model_id,
            max_options=1,
            _before_current_read=_before_current_read,
            _after_current_read=_after_current_read,
            **model_options_inputs(
                app_home,
                runtime_snapshot,
                storage_provider,
                **(
                    _published_model_inputs(
                        app_home,
                        source_roots,
                        runtime_snapshot,
                        selected,
                        mounted_runtime=_mounted_runtime,
                    )
                    if _mounted_runtime is not None
                    and _source_discovery is None
                    and _activation_candidates is None
                    else {
                        "_source_discovery": _source_discovery,
                        "_activation_candidates": _activation_candidates,
                    }
                ),
            ),
        )
        if (
            result.state != MODEL_PROVIDER_OPTIONS_READY
            or len(result.options) != 1
            or result.options[0].model_id != normalized_model_id
            or result.options[0].availability != MODEL_PROVIDER_OPTION_AVAILABLE
        ):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        return result.options[0]
    except ModelProviderOptionsError:
        raise
    except Exception:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None


def _resolve_model_provider_option_with_captured_resolver(
    *,
    app_home: Path,
    runtime_snapshot: PluginRuntimeLoadingResult,
    plugin_source_roots: tuple[Path, ...],
    provider: ActiveCapabilityProviderDescriptor,
    resolver_reference: ModelProviderOptionsResolverReference,
    resolver_callable: Callable[[Any, Any], Any],
    authority: ModelEmbeddingProviderAuthorityDescriptor,
    activation: ActivatedPluginManifestDigest,
    sidecar: ProviderContractSidecarResult,
    provider_artifact_digest: str,
    model_id: str,
    revalidate: Callable[[], None],
) -> ModelProviderOption:
    """Resolve one option through a pre-captured exact callback."""

    try:
        selected = captured_model_provider(
            provider=provider,
            resolver_reference=resolver_reference,
            resolver_callable=resolver_callable,
            authority=authority,
            activation=activation,
            sidecar=sidecar,
            provider_artifact_digest=provider_artifact_digest,
        )
        result = _query_selected_model_provider_options(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            selected=selected,
            requested_model_id=_require_identifier("model_id", model_id),
            max_options=1,
            resolver_callable=resolver_callable,
            **model_options_inputs(app_home, runtime_snapshot, revalidate=revalidate),
        )
        return _resolved_model_provider_option(result, model_id=model_id)
    except ModelProviderOptionsError:
        raise
    except Exception:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None


def _resolved_model_provider_option(result, *, model_id):
    if (
        result.state != MODEL_PROVIDER_OPTIONS_READY
        or len(result.options) != 1
        or result.options[0].model_id != model_id
        or result.options[0].availability != MODEL_PROVIDER_OPTION_AVAILABLE
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return result.options[0]


def inspect_model_provider_option(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_id: str,
    model_id: str,
    capability_name: str,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
    _revalidate: Callable[[], None] | None = None,
    storage_provider=None,
) -> ModelProviderOptionInspection:
    """Inspect exact model-option evidence without turning absence into authority.

    An unavailable result means that no trusted dynamic evidence could be obtained;
    callers may retain a structurally valid manual target.  A rejected result means
    trusted active-provider evidence contradicts the requested capability or exact
    model.  This query never invokes a model capability or grants permission.
    """

    try:
        app_home = resolve_home(home)
        source_roots = tuple(plugin_source_roots)
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_model_id = _require_identifier("model_id", model_id)
        if capability_name not in _MODEL_CAPABILITIES:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        provider = _trusted_active_provider_for_inspection(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        if provider is None:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        if provider.capability_name != capability_name:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        try:
            selected = _select_model_provider(
                runtime_snapshot,
                provider_id=normalized_provider_id,
            )
            published = _published_model_inputs(app_home, source_roots, runtime_snapshot, selected)
            storage_provider, revalidate = model_options_storage(
                app_home,
                runtime_snapshot,
                storage_provider,
                revalidate=_revalidate if _revalidate is not None else published.get("revalidate"),
            )
            result = _query_selected_model_provider_options(
                app_home=app_home,
                plugin_source_roots=source_roots,
                selected=selected,
                requested_model_id=normalized_model_id,
                max_options=1,
                _source_discovery=(
                    _source_discovery
                    if _source_discovery is not None
                    else published.get("_source_discovery")
                ),
                _activation_candidates=(
                    _activation_candidates
                    if _activation_candidates is not None
                    else published.get("_activation_candidates")
                ),
                revalidate=revalidate,
                storage_provider=storage_provider,
            )
        except _RequestedModelOptionSubstitutedError:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        except ModelProviderOptionsError:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        if result.state != MODEL_PROVIDER_OPTIONS_READY or len(result.options) != 1:
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        option = result.options[0]
        if (
            option.provider_id != normalized_provider_id
            or option.model_id != normalized_model_id
            or option.capability_name != capability_name
            or option.availability != MODEL_PROVIDER_OPTION_AVAILABLE
        ):
            return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_AVAILABLE, option=option)
    except (
        ModelProviderOptionsError,
        ConnectionContractResolutionError,
        _MountedRuntimeNamespaceChanged,
        _MountedRuntimeParticipantChanged,
    ):
        return _inspection(MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)


def _trusted_active_provider_for_inspection(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor | None:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        return None
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=None,
        )
        is not None
    ):
        return None
    registry = runtime_snapshot.active_capabilities
    if not registry.sealed:
        return None
    matches = tuple(
        candidate for candidate in registry.descriptors() if candidate.provider_id == provider_id
    )
    if len(matches) != 1:
        return None
    provider = matches[0]
    if type(provider) is not ActiveCapabilityProviderDescriptor:
        return None
    try:
        exact = ActiveCapabilityProviderDescriptor(
            provider_id=provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            risk_class=provider.risk_class,
        )
    except ActiveCapabilityRegistryError:
        return None
    if provider != exact:
        return None
    return exact


def _inspection(
    state: str,
    *,
    option: ModelProviderOption | None = None,
) -> ModelProviderOptionInspection:
    return ModelProviderOptionInspection(state=state, option=option)


def _select_model_provider(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> _SelectedModelProvider:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=None,
        )
        is not None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    registry = runtime_snapshot.active_capabilities
    if not registry.sealed:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    provider = _exact_one(
        candidate for candidate in registry.descriptors() if candidate.provider_id == provider_id
    )
    if (
        type(provider) is not ActiveCapabilityProviderDescriptor
        or provider.capability_name not in _MODEL_CAPABILITIES
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    exact_provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
    if provider != exact_provider:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    provider = exact_provider
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=provider.provider_plugin_id,
        )
        is not None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    resolver = _exact_one(
        candidate
        for candidate in runtime_snapshot.model_provider_option_resolvers
        if candidate.provider_id == provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
        and candidate.capability_name == provider.capability_name
    )
    if type(resolver) is not ModelProviderOptionsResolverReference:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    exact_resolver = ModelProviderOptionsResolverReference(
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
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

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
    provider_artifact_digest = _selected_provider_artifact_digest(
        runtime_snapshot,
        provider=provider,
        activation=activation,
    )

    return _SelectedModelProvider(
        provider=provider,
        resolver=exact_resolver,
        authority=authority,
        activation=activation,
        sidecars=sidecars,
        provider_artifact_digest=provider_artifact_digest,
    )


def _query_selected_model_provider_options(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    selected: _SelectedModelProvider,
    requested_model_id: str | None,
    max_options: int,
    resolver_callable: Callable[[Any, Any], Any] | None = None,
    revalidate: Callable[[], None] | None = None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
    storage_provider=None,
    _before_current_read=None,
    _after_current_read=None,
) -> ModelProviderOptionsResult:
    if revalidate is None and (_before_current_read is not None or _after_current_read is not None):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    provider = selected.provider
    resolver = selected.resolver
    authority = selected.authority
    artifact_digest = selected.provider_artifact_digest
    if _SHA256_DIGEST_PATTERN.fullmatch(artifact_digest) is None:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    def read_current_facts(session):
        if authority.connection_type_id is not None:
            resolve = (
                resolve_activated_connection_type
                if session is None
                else resolve_activated_connection_type_in_session
            )
            resolved = resolve(
                app_home,
                plugin_source_roots,
                authority.connection_type_id,
                **(
                    {"storage_provider": storage_provider}
                    if session is None
                    else {"storage_session": session}
                ),
                _source_discovery=_source_discovery,
                _activation_candidates=_activation_candidates,
            )
            if (
                resolved.plugin_id != provider.provider_plugin_id
                or resolved.connection_type_id != authority.connection_type_id
            ):
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if _before_current_read is not None and _before_current_read(session) is not None:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    if revalidate is None:
        read_current_facts(None)

    query = ModelProviderOptionsQuery(
        requested_model_id=requested_model_id,
        max_options=max_options,
        include_input_support=provider.capability_name == MODEL_INFER_CAPABILITY_NAME,
    )
    connection_review = None

    def record_definition_review(review: ConnectionDefinitionReview) -> None:
        nonlocal connection_review
        connection_review = review

    context = ModelProviderOptionsContext(
        app_home=app_home,
        storage_provider=storage_provider,
        plugin_source_roots=plugin_source_roots,
        selected_provider_plugin_id=provider.provider_plugin_id,
        bound_connection_type_id=authority.connection_type_id,
        _on_definition_review=record_definition_review,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    try:
        if revalidate is not None:
            # Every production caller supplies model_options_storage's owner;
            # custom host callbacks still execute after that read has closed.
            revalidation_result = revalidate(read_facts=read_current_facts)
            if revalidation_result is not None:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        raw_result = (
            resolver.resolve(query, context)
            if resolver_callable is None
            else resolver_callable(query, context)
        )
        if revalidate is not None:
            revalidation_result = (
                revalidate()
                if _after_current_read is None
                else revalidate(read_facts=_after_current_read)
            )
            if revalidation_result is not None:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        settings_requested, settings_available = context._connection_settings_outcome()
        if settings_requested and not settings_available:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        options = _validated_options(
            raw_result,
            provider=provider,
            authority=authority,
            provider_artifact_digest=artifact_digest,
            requested_model_id=requested_model_id,
            max_options=max_options,
            sidecars=selected.sidecars,
        )
    except _RequestedModelOptionSubstitutedError:
        raise
    except Exception:
        if connection_review is not None:
            raise ModelProviderConnectionReviewNeeded(connection_review) from None
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None
    finally:
        context._invalidate_operation_scope()

    return ModelProviderOptionsResult(
        app_home=app_home,
        state=MODEL_PROVIDER_OPTIONS_READY,
        reason=None,
        requested_provider_id=provider.provider_id,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        provider_artifact_digest=artifact_digest,
        options=options,
    )


def _validated_options(
    raw_result: Any,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    authority: ModelInferenceProviderAuthorityDescriptor
    | ModelEmbeddingProviderAuthorityDescriptor,
    provider_artifact_digest: str,
    requested_model_id: str | None,
    max_options: int,
    sidecars: tuple[ProviderContractSidecarResult, ...],
) -> tuple[ModelProviderOption, ...]:
    if (
        type(raw_result) is not dict
        or any(type(key) is not str for key in raw_result)
        or set(raw_result) != _MODEL_PROVIDER_OPTIONS_ENVELOPE_FIELDS
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    if (
        type(raw_result["schema_id"]) is not str
        or raw_result["schema_id"] != MODEL_PROVIDER_OPTIONS_SCHEMA_ID
        or type(raw_result["provider_id"]) is not str
        or raw_result["provider_id"] != provider.provider_id
        or type(raw_result["capability_name"]) is not str
        or raw_result["capability_name"] != provider.capability_name
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    raw_options = raw_result["options"]
    if type(raw_options) not in {list, tuple} or len(raw_options) > max_options:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    if requested_model_id is not None and len(raw_options) > 1:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    options: list[ModelProviderOption] = []
    seen_model_ids: set[str] = set()
    for raw_option in raw_options:
        if (
            type(raw_option) is not dict
            or any(type(key) is not str for key in raw_option)
            or raw_option.keys()
            not in (_MODEL_PROVIDER_OPTION_FIELDS, _INFERENCE_OPTION_INPUT_FIELDS)
        ):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        model_id = _require_identifier("model_id", raw_option["model_id"])
        if requested_model_id is not None and model_id != requested_model_id:
            raise _RequestedModelOptionSubstitutedError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if model_id in seen_model_ids:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        seen_model_ids.add(model_id)

        availability = raw_option["availability"]
        if type(availability) is not str or availability not in {
            MODEL_PROVIDER_OPTION_AVAILABLE,
            MODEL_PROVIDER_OPTION_UNAVAILABLE,
        }:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        if "supports_image_input" in raw_option and (
            provider.capability_name != MODEL_INFER_CAPABILITY_NAME
            or availability != MODEL_PROVIDER_OPTION_AVAILABLE
            or type(raw_option["supports_image_input"]) is not bool
        ):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        resolved_target = raw_option["resolved_target"]
        vector_space = None
        context_facts = None
        if provider.capability_name == MODEL_INFER_CAPABILITY_NAME:
            try:
                context_facts = parse_model_context_facts(resolved_target)
            except ValueError:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None
        elif availability == MODEL_PROVIDER_OPTION_AVAILABLE:
            if type(resolved_target) is not dict:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
            try:
                vector_space = resolve_embedding_vector_space(
                    provider=provider,
                    artifact_digest=provider_artifact_digest,
                    model_id=model_id,
                    target=resolved_target,
                    sidecars=sidecars,
                )
            except ModelEmbeddingContractValidationError:
                raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON) from None
        elif resolved_target is not None:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

        options.append(
            ModelProviderOption(
                schema_id=MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                capability_name=provider.capability_name,
                provider_class=authority.provider_class,
                data_egress_class=authority.data_egress_class,
                connection_type_id=authority.connection_type_id,
                provider_artifact_digest=provider_artifact_digest,
                model_id=model_id,
                availability=availability,
                vector_space=vector_space,
                context_facts=context_facts,
                supports_image_input=raw_option.get("supports_image_input"),
            )
        )
    return tuple(sorted(options, key=lambda option: option.model_id))


def _exact_model_authority(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
) -> ModelInferenceProviderAuthorityDescriptor | ModelEmbeddingProviderAuthorityDescriptor:
    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        authority_type = ModelInferenceProviderAuthorityDescriptor
        authorities = runtime_snapshot.model_inference_authorities
    elif capability_name == MODEL_EMBED_CAPABILITY_NAME:
        authority_type = ModelEmbeddingProviderAuthorityDescriptor
        authorities = runtime_snapshot.model_embedding_authorities
    else:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    authority = _exact_one(
        candidate
        for candidate in authorities
        if candidate.provider_id == provider_id
        and candidate.provider_plugin_id == provider_plugin_id
    )
    if type(authority) is not authority_type:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    exact_authority = authority_type(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if authority != exact_authority or any(
        callable(getattr(authority, field_info.name)) for field_info in fields(authority)
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return exact_authority


def _validated_provider_sidecars(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
) -> tuple[ProviderContractSidecarResult, ...]:
    candidates = tuple(
        candidate
        for candidate in runtime_snapshot.provider_contract_sidecars
        if candidate.provider_id == provider.provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
        and candidate.capability_name == provider.capability_name
    )
    if not candidates or activation.runtime_artifact_revision is None:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)

    exact_sidecars: list[ProviderContractSidecarResult] = []
    identities: set[tuple[str, str, str]] = set()
    for candidate in candidates:
        if type(candidate) is not ProviderContractSidecarResult:
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        exact = ProviderContractSidecarResult(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            activated_manifest_digest=candidate.activated_manifest_digest,
            runtime_artifact_revision=candidate.runtime_artifact_revision,
            steward_plugin_id=candidate.steward_plugin_id,
            contract_id=candidate.contract_id,
            contract_digest=candidate.contract_digest,
        )
        identity = (exact.steward_plugin_id, exact.contract_id, exact.contract_digest)
        if (
            candidate != exact
            or exact.activated_manifest_digest != activation.manifest_digest
            or exact.runtime_artifact_revision != activation.runtime_artifact_revision
            or identity in identities
        ):
            raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
        identities.add(identity)
        exact_sidecars.append(exact)
    return tuple(
        sorted(
            exact_sidecars,
            key=lambda sidecar: (
                sidecar.steward_plugin_id,
                sidecar.contract_id,
                sidecar.contract_digest,
            ),
        )
    )


def _selected_provider_artifact_digest(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
) -> str:
    runtime_revision = activation.runtime_artifact_revision
    if runtime_revision is None:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    if provider.capability_name != MODEL_EMBED_CAPABILITY_NAME:
        return runtime_revision

    matches = tuple(
        facet
        for facet in runtime_snapshot.model_embedding_runtime_artifact_facets
        if type(facet) is ModelEmbeddingProviderRuntimeArtifactFacet
        and facet.provider_id == provider.provider_id
        and facet.provider_plugin_id == provider.provider_plugin_id
        and facet.capability_name == provider.capability_name
    )
    if len(matches) != 1:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    facet = matches[0]
    if (
        facet.provider != provider
        or facet.activated_manifest_digest != activation.manifest_digest
        or facet.runtime_artifact_revision != runtime_revision
        or _SHA256_DIGEST_PATTERN.fullmatch(facet.provider_artifact_digest) is None
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return facet.provider_artifact_digest


def _exact_activation(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    activation = _exact_one(
        candidate
        for candidate in runtime_snapshot.activated_manifest_digests
        if candidate.plugin_id == plugin_id
    )
    if type(activation) is not ActivatedPluginManifestDigest:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    exact = ActivatedPluginManifestDigest(
        plugin_id=plugin_id,
        manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    if activation != exact:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return exact


def _exact_one(values: Iterable[Any]) -> Any:
    items = tuple(values)
    if len(items) != 1:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return items[0]


def _require_identifier(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    value = value if type(value) is str else str.__str__(value)
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > _MAX_IDENTIFIER_CHARACTERS
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return value


def _require_max_options(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MODEL_PROVIDER_OPTIONS_MAX_OPTIONS:
        raise ModelProviderOptionsError(MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON)
    return value


def _unavailable_result(
    *,
    app_home: Path,
    provider_id: str | None,
    selected: _SelectedModelProvider | None = None,
) -> ModelProviderOptionsResult:
    requested_provider_id = provider_id if type(provider_id) is str else "unavailable"
    provider = None if selected is None else selected.provider
    authority = None if selected is None else selected.authority
    artifact_digest = None if selected is None else selected.provider_artifact_digest
    return ModelProviderOptionsResult(
        app_home=app_home,
        state=MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
        reason=MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
        requested_provider_id=requested_provider_id,
        provider_id=None if provider is None else provider.provider_id,
        provider_plugin_id=None if provider is None else provider.provider_plugin_id,
        capability_name=None if provider is None else provider.capability_name,
        provider_class=None if authority is None else authority.provider_class,
        data_egress_class=None if authority is None else authority.data_egress_class,
        connection_type_id=None if authority is None else authority.connection_type_id,
        provider_artifact_digest=artifact_digest,
        options=(),
    )
