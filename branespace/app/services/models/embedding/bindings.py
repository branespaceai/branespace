from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
    _require_exact_provider_runtime_route_identity,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
    _PublishedRuntimeParticipant,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _SHA256_DIGEST_PATTERN as _SHA256_DIGEST_PATTERN,
)
from branespace.app.services.models.embedding.binding_evidence import (
    MODEL_EMBED_BINDING_SCHEMA_ID as MODEL_EMBED_BINDING_SCHEMA_ID,
)
from branespace.app.services.models.embedding.binding_evidence import (
    MODEL_EMBED_BINDING_SCHEMA_VERSION as MODEL_EMBED_BINDING_SCHEMA_VERSION,
)
from branespace.app.services.models.embedding.binding_evidence import (
    MODEL_EMBED_BINDING_UNAVAILABLE_REASON as MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
)
from branespace.app.services.models.embedding.binding_evidence import (
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID as MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.app.services.models.embedding.binding_evidence import (
    ModelEmbeddingBindingError as ModelEmbeddingBindingError,
)
from branespace.app.services.models.embedding.binding_evidence import (
    ModelEmbeddingBindingResolution as ModelEmbeddingBindingResolution,
)
from branespace.app.services.models.embedding.binding_evidence import (
    ModelEmbeddingOperationBindingContext as ModelEmbeddingOperationBindingContext,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _binding_from_evidence as _binding_from_evidence,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _contract_package_integrity_matches as _contract_package_integrity_matches,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_activation as _exact_activation,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_contract_reference as _exact_contract_reference,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_one as _exact_one,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_profile_scoped_source_records as _exact_profile_scoped_source_records,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_selected_route_entry as _exact_selected_route_entry,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _exact_source_records as _exact_source_records,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _model_embedding_vector_space_from_option as _model_embedding_vector_space_from_option,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _ModelEmbeddingBindingEvidence as _ModelEmbeddingBindingEvidence,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _ModelEmbeddingStaticEvidence as _ModelEmbeddingStaticEvidence,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _PreparedModelEmbeddingDefinition,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _profile_scoped_source_roots as _profile_scoped_source_roots,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _require_digest as _require_digest,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _require_profile_scoped_runtime_health as _require_profile_scoped_runtime_health,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _require_text as _require_text,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _resolve_model_embedding_static_evidence as _resolve_model_embedding_static_evidence,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _select_model_embedding_static_entry as _select_model_embedding_static_entry,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _snapshot_profile_scoped_activation as _snapshot_profile_scoped_activation,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _snapshot_profile_scoped_sidecar as _snapshot_profile_scoped_sidecar,
)
from branespace.app.services.models.embedding.binding_evidence import (
    _static_route_identity as _static_route_identity,
)
from branespace.app.services.models.embedding.provider_artifact_compatibility import (
    ModelEmbeddingProviderArtifactCompatibilityError,
    resolve_compatible_model_embedding_vector_space,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.app.services.models.provider_options.queries import (
    _resolve_model_provider_option_with_captured_resolver,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingRouteCurrentness:
    app_home: Path
    caller_plugin_id: str
    provider_id: str
    model_id: str
    _source_roots: tuple[Path, ...] = field(repr=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False)
    _static: _ModelEmbeddingStaticEvidence = field(repr=False)
    options_resolver: ModelProviderOptionsResolverReference = field(repr=False)
    options_resolver_callable: Any = field(repr=False, compare=False)
    options_resolver_snapshot: ModelProviderOptionsResolverReference = field(repr=False)
    artifact_identities: tuple[tuple[str, str, tuple[str, ...]], ...] = field(repr=False)
    _publication: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _publication_identity: _PublishedRuntimeParticipant | None = field(default=None, repr=False)
    _definition: _PreparedModelEmbeddingDefinition | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return "<profile-scoped model embedding route currentness>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ProfileScopedModelEmbeddingBindingCurrentness:
    binding: ModelEmbeddingOperationBindingContext = field(repr=False)
    _route: _ProfileScopedModelEmbeddingRouteCurrentness = field(repr=False)
    _verified_binding_digest: str = field(repr=False)

    def __repr__(self) -> str:
        return "<profile-scoped model embedding binding currentness>"


def resolve_model_embedding_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    storage_provider=None,
) -> ModelEmbeddingBindingResolution:
    """Resolve exact runtime evidence without invoking the embedding handler."""
    try:
        evidence = _resolve_model_embedding_binding_evidence(
            home=home,
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
            storage_provider=storage_provider,
        )
        binding = _binding_from_evidence(
            caller_plugin_id=caller_plugin_id,
            model_id=model_id,
            evidence=evidence,
        )
        return ModelEmbeddingBindingResolution(
            provider_descriptor=evidence.provider_descriptor,
            authority=evidence.authority,
            binding=binding,
            vector_space=binding.vector_space,
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def resolve_model_embedding_operation_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    storage_provider=None,
) -> ModelEmbeddingOperationBindingContext:
    return resolve_model_embedding_binding(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        storage_provider=storage_provider,
    ).binding


def _resolve_compatible_model_embedding_operation_binding(
    *,
    home: Path | None,
    runtime_snapshot: PluginRuntimeLoadingResult,
    binding: ModelEmbeddingOperationBindingContext,
    expected_vector_space_digest: str,
    _history_reader=None,
) -> ModelEmbeddingOperationBindingContext:
    """Bind a current runtime to one host-proven equivalent legacy vector space."""

    try:
        if type(binding) is not ModelEmbeddingOperationBindingContext:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        facet = _exact_one(
            candidate
            for candidate in runtime_snapshot.model_embedding_runtime_artifact_facets
            if type(candidate) is ModelEmbeddingProviderRuntimeArtifactFacet
            and candidate.provider_id == binding.provider_id
            and candidate.provider_plugin_id == binding.provider_plugin_id
            and candidate.capability_name == MODEL_EMBED_CAPABILITY_NAME
        )
        if (
            type(facet) is not ModelEmbeddingProviderRuntimeArtifactFacet
            or facet.activated_manifest_digest != binding.provider_activated_manifest_digest
            or facet.runtime_artifact_revision != binding.provider_runtime_artifact_revision
        ):
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        vector_space = resolve_compatible_model_embedding_vector_space(
            app_home=resolve_home(home),
            runtime_snapshot=runtime_snapshot,
            current_vector_space=binding.vector_space,
            artifact_facet=facet,
            expected_vector_space_digest=expected_vector_space_digest,
            _history_reader=_history_reader,
        )
        compatible = _model_embedding_binding_with_vector_space(
            binding=binding,
            vector_space=vector_space,
        )
        if compatible.vector_space_digest != expected_vector_space_digest:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        return compatible
    except ModelEmbeddingBindingError:
        raise
    except (
        AttributeError,
        ModelEmbeddingProviderArtifactCompatibilityError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _resolve_profile_scoped_model_embedding_operation_binding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    host_revalidate: Callable[[], None],
    mounted_runtime=None,
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    """Resolve one binding while sealing its pre-callback runtime route."""

    try:
        if not callable(host_revalidate):
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        roots = _profile_scoped_source_roots(plugin_source_roots)
        route = _capture_profile_scoped_model_embedding_route_currentness(
            mounted_runtime=mounted_runtime,
            home=home,
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
        )
        vector_space = _resolve_profile_scoped_model_embedding_vector_space(
            runtime_snapshot=runtime_snapshot,
            route=route,
            host_revalidate=host_revalidate,
        )
        binding = _binding_from_evidence(
            caller_plugin_id=caller_plugin_id,
            model_id=model_id,
            evidence=_ModelEmbeddingBindingEvidence(
                provider_descriptor=route._static.provider_descriptor,
                authority=route._static.authority_snapshot,
                caller_activation=route._static.caller_activation,
                provider_activation=route._static.provider_activation,
                package=route._static.package,
                caller_reference=route._static.caller_reference,
                provider_reference=route._static.provider_reference,
                sidecar=route._static.sidecar,
                vector_space=vector_space,
            ),
        )
        seal = _seal_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            binding=binding,
            route=route,
        )
        return binding, seal
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _resolve_compatible_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    binding: ModelEmbeddingOperationBindingContext,
    seal: _ProfileScopedModelEmbeddingBindingCurrentness,
    expected_vector_space_digest: str,
) -> tuple[
    ModelEmbeddingOperationBindingContext,
    _ProfileScopedModelEmbeddingBindingCurrentness,
]:
    """Rebind one sealed profile route to a proven equivalent legacy vector space."""

    try:
        roots = tuple(plugin_source_roots)
        if (
            type(binding) is not ModelEmbeddingOperationBindingContext
            or type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
            or seal.binding is not binding
        ):
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        route = seal._route
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        vector_space = resolve_compatible_model_embedding_vector_space(
            app_home=route.app_home,
            runtime_snapshot=runtime_snapshot,
            current_vector_space=binding.vector_space,
            artifact_facet=route._static.provider_artifact_facet,
            expected_vector_space_digest=expected_vector_space_digest,
            _history_reader=(
                route._publication._read_runtime_history
                if route._publication is not None and route._publication._mounted is not None
                else None
            ),
        )
        compatible = _model_embedding_binding_with_vector_space(
            binding=binding,
            vector_space=vector_space,
        )
        if compatible.vector_space_digest != expected_vector_space_digest:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        compatible_seal = _seal_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            binding=compatible,
            route=route,
        )
        return compatible, compatible_seal
    except ModelEmbeddingBindingError:
        raise
    except (
        AttributeError,
        ModelEmbeddingProviderArtifactCompatibilityError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _capture_profile_scoped_model_embedding_route_currentness(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    mounted_runtime=None,
) -> _ProfileScopedModelEmbeddingRouteCurrentness:
    """Capture the exact static route before any provider callback can run."""

    try:
        roots = _profile_scoped_source_roots(plugin_source_roots)
        return _resolve_profile_scoped_model_embedding_route_currentness(
            mounted_runtime=mounted_runtime,
            app_home=resolve_home(home),
            plugin_source_roots=roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=_require_text("caller_plugin_id", caller_plugin_id),
            provider_id=_require_text("provider_id", provider_id),
            model_id=_require_text("model_id", model_id),
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _seal_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    binding: ModelEmbeddingOperationBindingContext,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> _ProfileScopedModelEmbeddingBindingCurrentness:
    """Join one returned binding to its pre-callback route without callbacks."""

    try:
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        _require_profile_scoped_model_embedding_binding_matches_route(
            binding=binding,
            route=route,
        )
        return _ProfileScopedModelEmbeddingBindingCurrentness(
            binding=binding,
            _route=route,
            _verified_binding_digest=binding.digest,
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _revalidate_profile_scoped_model_embedding_operation_binding(
    *,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    seal: _ProfileScopedModelEmbeddingBindingCurrentness,
) -> None:
    """Revalidate a sealed embedding route without invoking plugin callbacks."""

    try:
        if type(seal) is not _ProfileScopedModelEmbeddingBindingCurrentness:
            raise ValueError
        route = seal._route
        if (
            type(route) is not _ProfileScopedModelEmbeddingRouteCurrentness
            or type(seal.binding) is not ModelEmbeddingOperationBindingContext
            or type(seal._verified_binding_digest) is not str
        ):
            raise ValueError
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=tuple(plugin_source_roots),
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        _require_profile_scoped_model_embedding_binding_matches_route(
            binding=seal.binding,
            route=route,
            verified_binding_digest=(
                seal._verified_binding_digest if route._publication is not None else None
            ),
        )
    except ModelEmbeddingBindingError:
        raise
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None


def _resolve_model_embedding_vector_space(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    model_id: str,
    static: _ModelEmbeddingStaticEvidence,
    storage_provider=None,
) -> ModelEmbeddingVectorSpace:
    provider_id = static.provider_descriptor.provider_id
    option = resolve_model_provider_option(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        model_id=model_id,
        storage_provider=storage_provider,
    )
    return _model_embedding_vector_space_from_option(
        option=option,
        model_id=model_id,
        static=static,
    )


def _resolve_profile_scoped_model_embedding_vector_space(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
    host_revalidate: Callable[[], None],
) -> ModelEmbeddingVectorSpace:
    def revalidate_callback_boundary() -> None:
        _revalidate_profile_scoped_model_embedding_route_currentness(
            plugin_source_roots=route._source_roots,
            runtime_snapshot=runtime_snapshot,
            route=route,
        )
        if host_revalidate() is not None:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    option = _resolve_model_provider_option_with_captured_resolver(
        app_home=route.app_home,
        runtime_snapshot=runtime_snapshot,
        plugin_source_roots=route._source_roots,
        provider=route._static.provider_descriptor,
        resolver_reference=route.options_resolver,
        resolver_callable=route.options_resolver_callable,
        authority=route._static.authority_snapshot,
        activation=route._static.provider_activation,
        sidecar=route._static.sidecar,
        provider_artifact_digest=(route._static.provider_artifact_facet.provider_artifact_digest),
        model_id=route.model_id,
        revalidate=revalidate_callback_boundary,
    )
    return _model_embedding_vector_space_from_option(
        option=option,
        model_id=route.model_id,
        static=route._static,
    )


def _resolve_model_embedding_binding_evidence(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    storage_provider=None,
) -> _ModelEmbeddingBindingEvidence:
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=False,
    )
    vector_space = _resolve_model_embedding_vector_space(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        model_id=model_id,
        static=static,
        storage_provider=storage_provider,
    )
    return _ModelEmbeddingBindingEvidence(
        provider_descriptor=static.provider_descriptor,
        authority=static.authority,
        caller_activation=static.caller_activation,
        provider_activation=static.provider_activation,
        package=static.package,
        caller_reference=static.caller_reference,
        provider_reference=static.provider_reference,
        sidecar=static.sidecar,
        vector_space=vector_space,
    )


def _resolve_profile_scoped_model_embedding_route_currentness(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    mounted_runtime=None,
) -> _ProfileScopedModelEmbeddingRouteCurrentness:
    plugin_source_roots = _profile_scoped_source_roots(plugin_source_roots)
    publication = None
    published_sources = None
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    if runtime_snapshot._publication_metadata is not None:
        provider = _exact_selected_route_entry(
            runtime_snapshot.active_capabilities.descriptors_for(MODEL_EMBED_CAPABILITY_NAME),
            identity=lambda candidate: (getattr(candidate, "provider_id", None),),
            identity_fields=("provider_id",),
            selected_identity=(provider_id,),
            expected_type=ActiveCapabilityProviderDescriptor,
        )
        publication = _capture_published_runtime_participant(
            mounted_runtime=mounted_runtime,
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=runtime_snapshot,
            selected_plugin_ids=tuple(
                dict.fromkeys((caller_plugin_id, provider.provider_plugin_id))
            ),
        )
        discovery = publication._source_discovery()
        if discovery.errors or discovery.conflicts:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        published_sources = discovery.records
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        profile_scoped=True,
        _source_records=published_sources,
    )
    provider_plugin_id = static.provider_descriptor.provider_plugin_id
    runtime_route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime_snapshot,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
        contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=MODEL_EMBED_CONTRACT_ID,
        contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
        require_context=True,
    )

    options_resolver = _exact_selected_route_entry(
        runtime_snapshot.model_provider_option_resolvers,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        ),
        identity_fields=("provider_id", "provider_plugin_id", "capability_name"),
        selected_identity=(provider_id, provider_plugin_id, MODEL_EMBED_CAPABILITY_NAME),
        expected_type=ModelProviderOptionsResolverReference,
    )
    if type(options_resolver) is not ModelProviderOptionsResolverReference:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    options_resolver_callable = object.__getattribute__(options_resolver, "resolver")
    exact_options_resolver = ModelProviderOptionsResolverReference(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        resolver=options_resolver_callable,
    )
    if options_resolver != exact_options_resolver:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    source_records = {record.manifest.id: record for record in static.source_records}
    activations_by_id = {
        caller_plugin_id: static.caller_activation,
        provider_plugin_id: static.provider_activation,
    }
    artifact_identities = tuple(
        (
            _profile_scoped_runtime_artifact_identity(
                app_home=app_home,
                record=source_records[plugin_id],
                activation=activations_by_id[plugin_id],
            )
            if publication is None
            else _profile_scoped_declared_artifact_identity(
                record=source_records[plugin_id], activation=activations_by_id[plugin_id]
            )
        )
        for plugin_id in dict.fromkeys((caller_plugin_id, provider_plugin_id))
    )
    options_resolver_snapshot = ModelProviderOptionsResolverReference(
        provider_id=options_resolver.provider_id,
        provider_plugin_id=options_resolver.provider_plugin_id,
        capability_name=options_resolver.capability_name,
        resolver=options_resolver_callable,
    )
    route = _ProfileScopedModelEmbeddingRouteCurrentness(
        app_home=app_home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        _source_roots=plugin_source_roots,
        _runtime_route=runtime_route,
        _static=static,
        options_resolver=options_resolver,
        options_resolver_callable=options_resolver_callable,
        options_resolver_snapshot=options_resolver_snapshot,
        artifact_identities=artifact_identities,
        _publication=publication,
        _publication_identity=publication,
        _definition=None
        if publication is None
        else _PreparedModelEmbeddingDefinition.capture(static),
    )

    _require_profile_scoped_publication_current(
        route=route,
        runtime_snapshot=runtime_snapshot,
        plugin_source_roots=plugin_source_roots,
        expected_publication=publication,
    )
    return route


def _profile_scoped_runtime_artifact_identity(
    *,
    app_home: Path,
    record: SourcePluginRecord,
    activation: ActivatedPluginManifestDigest,
) -> tuple[str, str, tuple[str, ...]]:
    if (
        type(record) is not SourcePluginRecord
        or type(activation) is not ActivatedPluginManifestDigest
        or record.manifest.id != activation.plugin_id
        or manifest_contract_digest(record.manifest) != activation.manifest_digest
        or activation.runtime_artifact_revision is None
        or not record.manifest.runtime_artifacts
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    stage = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=activation.plugin_id,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    artifact_paths = tuple(artifact.path for artifact in stage.artifacts)
    if artifact_paths != record.manifest.runtime_artifacts:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return activation.plugin_id, activation.runtime_artifact_revision, artifact_paths


def _profile_scoped_declared_artifact_identity(
    *, record: SourcePluginRecord, activation: ActivatedPluginManifestDigest
) -> tuple[str, str, tuple[str, ...]]:
    """Validate retained declaration values; the caller owns publication custody."""
    if (
        type(record) is not SourcePluginRecord
        or type(activation) is not ActivatedPluginManifestDigest
        or record.manifest.id != activation.plugin_id
        or manifest_contract_digest(record.manifest) != activation.manifest_digest
        or activation.runtime_artifact_revision is None
        or not record.manifest.runtime_artifacts
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    return (
        activation.plugin_id,
        activation.runtime_artifact_revision,
        record.manifest.runtime_artifacts,
    )


def _revalidate_profile_scoped_model_embedding_route_currentness(
    *,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
) -> None:
    plugin_source_roots = _profile_scoped_source_roots(plugin_source_roots)
    if (
        type(route) is not _ProfileScopedModelEmbeddingRouteCurrentness
        or type(route._runtime_route) is not _ExactProviderRuntimeRouteSeal
        or type(route._static) is not _ModelEmbeddingStaticEvidence
        or plugin_source_roots != route._source_roots
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    publication = route._publication
    _require_profile_scoped_publication_current(
        route=route,
        runtime_snapshot=runtime_snapshot,
        plugin_source_roots=plugin_source_roots,
        expected_publication=publication,
    )
    sealed_static = route._static
    _require_exact_provider_runtime_route_identity(
        seal=route._runtime_route,
        provider_id=sealed_static.provider_descriptor.provider_id,
        provider_plugin_id=sealed_static.provider_descriptor.provider_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=sealed_static.provider_descriptor.risk_class,
        contract_steward_plugin_id=sealed_static.sidecar.steward_plugin_id,
        contract_id=sealed_static.sidecar.contract_id,
        contract_digest=sealed_static.sidecar.contract_digest,
        require_context=True,
    )
    _revalidate_exact_provider_runtime_route(
        runtime_snapshot=runtime_snapshot,
        seal=route._runtime_route,
    )
    static = _resolve_model_embedding_static_evidence(
        plugin_source_roots=plugin_source_roots,
        runtime_snapshot=runtime_snapshot,
        caller_plugin_id=route.caller_plugin_id,
        provider_id=route.provider_id,
        profile_scoped=True,
        _source_records=None if publication is None else sealed_static.source_records,
        _prepared_definition=None if publication is None else route._definition,
    )
    options_resolver = _exact_selected_route_entry(
        runtime_snapshot.model_provider_option_resolvers,
        identity=lambda candidate: (
            getattr(candidate, "provider_id", None),
            getattr(candidate, "provider_plugin_id", None),
            getattr(candidate, "capability_name", None),
        ),
        identity_fields=("provider_id", "provider_plugin_id", "capability_name"),
        selected_identity=(
            route.provider_id,
            static.provider_descriptor.provider_plugin_id,
            MODEL_EMBED_CAPABILITY_NAME,
        ),
        expected_type=ModelProviderOptionsResolverReference,
    )
    options_resolver_callable = object.__getattribute__(options_resolver, "resolver")
    options_resolver_snapshot = ModelProviderOptionsResolverReference(
        provider_id=options_resolver.provider_id,
        provider_plugin_id=options_resolver.provider_plugin_id,
        capability_name=options_resolver.capability_name,
        resolver=options_resolver_callable,
    )
    source_records = {record.manifest.id: record for record in static.source_records}
    provider_plugin_id = static.provider_descriptor.provider_plugin_id
    activations_by_id = {
        route.caller_plugin_id: static.caller_activation,
        provider_plugin_id: static.provider_activation,
    }
    artifact_identities = tuple(
        (
            _profile_scoped_runtime_artifact_identity(
                app_home=route.app_home,
                record=source_records[plugin_id],
                activation=activations_by_id[plugin_id],
            )
            if publication is None
            else _profile_scoped_declared_artifact_identity(
                record=source_records[plugin_id], activation=activations_by_id[plugin_id]
            )
        )
        for plugin_id in dict.fromkeys((route.caller_plugin_id, provider_plugin_id))
    )
    if (
        static.authority is not sealed_static.authority
        or static.caller_activation_reference is not sealed_static.caller_activation_reference
        or options_resolver is not route.options_resolver
        or options_resolver_callable is not route.options_resolver_callable
        or static.provider_descriptor != sealed_static.provider_descriptor
        or static.authority_snapshot != sealed_static.authority_snapshot
        or static.caller_activation != sealed_static.caller_activation
        or static.provider_activation != sealed_static.provider_activation
        or static.package != sealed_static.package
        or static.caller_reference != sealed_static.caller_reference
        or static.provider_reference != sealed_static.provider_reference
        or static.sidecar != sealed_static.sidecar
        or static.provider_artifact_facet_reference
        is not sealed_static.provider_artifact_facet_reference
        or static.provider_artifact_facet != sealed_static.provider_artifact_facet
        or static.source_identities != sealed_static.source_identities
        or options_resolver_snapshot != route.options_resolver_snapshot
        or artifact_identities != route.artifact_identities
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)

    _require_profile_scoped_publication_current(
        route=route,
        runtime_snapshot=runtime_snapshot,
        plugin_source_roots=plugin_source_roots,
        expected_publication=publication,
    )


def _require_profile_scoped_publication_current(
    *, route, runtime_snapshot, plugin_source_roots, expected_publication
):
    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or route._publication is not expected_publication
        or route._publication_identity is not expected_publication
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    if expected_publication is None:
        if runtime_snapshot._publication_metadata is not None:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        return
    if type(
        expected_publication
    ) is not _PublishedRuntimeParticipant or expected_publication._selected != tuple(
        dict.fromkeys(
            (route.caller_plugin_id, route._static.provider_descriptor.provider_plugin_id)
        )
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    expected_publication._require_current(
        runtime_snapshot=runtime_snapshot,
        home=route.app_home,
        plugin_source_roots=plugin_source_roots,
    )


def _require_profile_scoped_model_embedding_binding_matches_route(
    *,
    binding: ModelEmbeddingOperationBindingContext,
    route: _ProfileScopedModelEmbeddingRouteCurrentness,
    verified_binding_digest: str | None = None,
) -> None:
    if (
        type(binding) is not ModelEmbeddingOperationBindingContext
        or type(route._static) is not _ModelEmbeddingStaticEvidence
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    static = route._static
    exact = replace(binding)
    if (
        exact != binding
        or exact.digest != binding.digest
        or exact.vector_space_digest != binding.vector_space_digest
        or binding.caller_plugin_id != route.caller_plugin_id
        or binding.caller_activated_manifest_digest != static.caller_activation.manifest_digest
        or binding.provider_id != static.provider_descriptor.provider_id
        or binding.provider_plugin_id != static.provider_descriptor.provider_plugin_id
        or binding.provider_activated_manifest_digest != static.provider_activation.manifest_digest
        or binding.provider_runtime_artifact_revision
        != static.provider_activation.runtime_artifact_revision
        or binding.provider_class != static.authority_snapshot.provider_class
        or binding.data_egress_class != static.authority_snapshot.data_egress_class
        or binding.connection_type_id != static.authority_snapshot.connection_type_id
        or binding.risk_class != static.provider_descriptor.risk_class.value
        or binding.contract_steward_plugin_id != static.sidecar.steward_plugin_id
        or binding.contract_id != static.sidecar.contract_id
        or binding.contract_digest != static.sidecar.contract_digest
        or binding.model_id != route.model_id
    ):
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
    if verified_binding_digest is not None:
        # Published release facts include the historical compatibility proof
        # admitted when this exact binding was sealed. Live route/publication
        # checks above still invalidate selected lifecycle changes; authority
        # remains with the operation's independent current grant checks.
        if type(verified_binding_digest) is not str or exact.digest != verified_binding_digest:
            raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)
        return
    current_payload = dict(binding.vector_space.payload)
    current_payload["provider_artifact_digest"] = (
        static.provider_artifact_facet.provider_artifact_digest
    )
    try:
        compatible_vector_space = resolve_compatible_model_embedding_vector_space(
            app_home=route.app_home,
            runtime_snapshot=route._runtime_route._runtime_snapshot,
            current_vector_space=ModelEmbeddingVectorSpace.from_payload(current_payload),
            artifact_facet=static.provider_artifact_facet,
            expected_vector_space_digest=binding.vector_space_digest,
            _history_reader=(
                route._publication._read_runtime_history
                if route._publication is not None and route._publication._mounted is not None
                else None
            ),
        )
    except ModelEmbeddingProviderArtifactCompatibilityError, TypeError, ValueError:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON) from None
    if compatible_vector_space != binding.vector_space:
        raise ModelEmbeddingBindingError(MODEL_EMBED_BINDING_UNAVAILABLE_REASON)


def _model_embedding_binding_with_vector_space(
    *,
    binding: ModelEmbeddingOperationBindingContext,
    vector_space: ModelEmbeddingVectorSpace,
) -> ModelEmbeddingOperationBindingContext:
    return replace(binding, vector_space=vector_space)
