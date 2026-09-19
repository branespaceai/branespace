from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_provider_runtime_artifact_digest,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_paths,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

from ..loading.dtos import ModelProviderOptionsResolverReference, ProviderHandlerReference


class ModelEmbeddingProviderRuntimeArtifactFacetValidationError(ValueError):
    """Raised when a model.embed provider artifact facet cannot be materialized."""


@dataclass(frozen=True, slots=True)
class ModelEmbeddingProviderRuntimeArtifactFacet:
    provider: ActiveCapabilityProviderDescriptor
    activated_manifest_digest: str
    runtime_artifact_revision: str
    provider_artifact_digest: str
    artifact_paths: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.provider) is not ActiveCapabilityProviderDescriptor:
            raise TypeError("model embedding runtime artifact facet provider is malformed.")
        try:
            provider = ActiveCapabilityProviderDescriptor(
                provider_id=object.__getattribute__(self.provider, "provider_id"),
                provider_plugin_id=object.__getattribute__(
                    self.provider,
                    "provider_plugin_id",
                ),
                capability_name=object.__getattribute__(self.provider, "capability_name"),
                risk_class=object.__getattribute__(self.provider, "risk_class"),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("model embedding runtime artifact facet provider is invalid.") from exc
        if provider.capability_name != MODEL_EMBED_CAPABILITY_NAME:
            raise ValueError("model embedding runtime artifact facet must provide model.embed.")
        if provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS:
            raise ValueError("model.embed provider must be registered at high risk.")
        try:
            artifact_paths = validate_runtime_artifact_paths(self.artifact_paths)
            manifest_digest = validate_runtime_artifact_digest(
                self.activated_manifest_digest,
                field_name="activated_manifest_digest",
            )
            runtime_revision = validate_runtime_artifact_digest(
                self.runtime_artifact_revision,
                field_name="runtime_artifact_revision",
            )
            provider_digest = validate_runtime_artifact_digest(
                self.provider_artifact_digest,
                field_name="provider_artifact_digest",
            )
        except RuntimeArtifactValidationError as exc:
            raise ValueError(str(exc)) from exc
        if not artifact_paths:
            raise ValueError("model embedding runtime artifact facet paths must not be empty.")
        object.__setattr__(self, "provider", provider)
        object.__setattr__(self, "activated_manifest_digest", manifest_digest)
        object.__setattr__(self, "runtime_artifact_revision", runtime_revision)
        object.__setattr__(self, "provider_artifact_digest", provider_digest)
        object.__setattr__(self, "artifact_paths", artifact_paths)

    @property
    def provider_id(self) -> str:
        return self.provider.provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self.provider.provider_plugin_id

    @property
    def capability_name(self) -> str:
        return self.provider.capability_name


def materialize_model_embedding_provider_runtime_artifact_facets(
    activated: ActivatedPluginManifest,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    option_resolvers: Iterable[ModelProviderOptionsResolverReference],
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    runtime_import_provenance: RuntimeArtifactImportProvenance | None,
) -> tuple[ModelEmbeddingProviderRuntimeArtifactFacet, ...]:
    embedding_providers = tuple(
        provider
        for provider in providers
        if provider.provider_plugin_id == activated.plugin_id
        and provider.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    declarations = tuple(
        declaration
        for declaration in activated.manifest.provider_runtime_artifacts
        if declaration.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    if not embedding_providers and not declarations:
        return ()
    if not activated.manifest.runtime_artifacts:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed providers require a declared runtime artifact set"
        )
    runtime_revision = activated.runtime_artifact_revision
    if runtime_revision is None:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed providers require an activated runtime artifact revision"
        )
    if type(runtime_import_provenance) is not RuntimeArtifactImportProvenance:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed provider runtime artifact provenance is unavailable."
        )

    artifacts_by_path = _verified_snapshot_artifacts_by_path(
        activated,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    )
    providers_by_id: dict[str, list[ActiveCapabilityProviderDescriptor]] = {}
    for provider in embedding_providers:
        providers_by_id.setdefault(provider.provider_id, []).append(provider)
    if any(len(matches) != 1 for matches in providers_by_id.values()):
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed provider runtime artifact facets require unique provider descriptors."
        )

    declarations_by_id = {declaration.provider_id: declaration for declaration in declarations}
    if declarations and set(declarations_by_id) != set(providers_by_id):
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "provider_runtime_artifacts must exactly cover this plugin's model.embed providers."
        )

    handlers_by_id: dict[str, list[ProviderHandlerReference]] = {}
    for handler in handlers:
        if (
            handler.provider_plugin_id == activated.plugin_id
            and handler.capability_name == MODEL_EMBED_CAPABILITY_NAME
        ):
            handlers_by_id.setdefault(handler.provider_id, []).append(handler)
    resolvers_by_id: dict[str, list[ModelProviderOptionsResolverReference]] = {}
    for resolver in option_resolvers:
        if (
            resolver.provider_plugin_id == activated.plugin_id
            and resolver.capability_name == MODEL_EMBED_CAPABILITY_NAME
        ):
            resolvers_by_id.setdefault(resolver.provider_id, []).append(resolver)

    facets: list[ModelEmbeddingProviderRuntimeArtifactFacet] = []
    for provider_id in sorted(providers_by_id):
        provider = providers_by_id[provider_id][0]
        matching_handlers = handlers_by_id.get(provider_id, ())
        if len(matching_handlers) != 1:
            raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
                f"model.embed provider must have exactly one runtime handler: {provider_id}."
            )
        matching_resolvers = resolvers_by_id.get(provider_id, ())
        if len(matching_resolvers) != 1:
            raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
                f"model.embed provider must have exactly one options resolver: {provider_id}."
            )

        declaration = declarations_by_id.get(provider_id)
        if declaration is None:
            artifact_paths = activated.manifest.runtime_artifacts
            provider_digest = runtime_revision
        else:
            artifact_paths = declaration.artifact_paths
            try:
                provider_digest = derive_provider_runtime_artifact_digest(
                    plugin_id=activated.plugin_id,
                    provider_id=provider.provider_id,
                    capability_name=provider.capability_name,
                    artifacts=tuple(artifacts_by_path[path] for path in artifact_paths),
                )
            except (KeyError, RuntimeArtifactValidationError) as exc:
                raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
                    "model.embed provider runtime artifact subset is not present in the "
                    "verified snapshot."
                ) from exc

        _require_callable_in_artifact_paths(
            matching_handlers[0].handler,
            callable_kind="handler",
            provider_id=provider_id,
            artifact_paths=artifact_paths,
            provenance=runtime_import_provenance,
        )
        _require_callable_in_artifact_paths(
            matching_resolvers[0].resolver,
            callable_kind="options resolver",
            provider_id=provider_id,
            artifact_paths=artifact_paths,
            provenance=runtime_import_provenance,
        )
        try:
            facets.append(
                ModelEmbeddingProviderRuntimeArtifactFacet(
                    provider=provider,
                    activated_manifest_digest=activated.manifest_digest,
                    runtime_artifact_revision=runtime_revision,
                    provider_artifact_digest=provider_digest,
                    artifact_paths=artifact_paths,
                )
            )
        except (TypeError, ValueError) as exc:
            raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(str(exc)) from exc
    return tuple(facets)


def _verified_snapshot_artifacts_by_path(
    activated: ActivatedPluginManifest,
    *,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> dict[str, RuntimeArtifactFile]:
    if type(runtime_artifact_snapshot) is not PluginRuntimeArtifactSnapshot:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed providers require an exact verified runtime artifact snapshot."
        )
    try:
        snapshot_plugin_id = object.__getattribute__(runtime_artifact_snapshot, "plugin_id")
        snapshot_revision = object.__getattribute__(
            runtime_artifact_snapshot,
            "runtime_artifact_revision",
        )
        snapshot_artifacts = object.__getattribute__(runtime_artifact_snapshot, "artifacts")
        snapshot_contents = object.__getattribute__(runtime_artifact_snapshot, "contents")
        if type(snapshot_artifacts) is not tuple or not all(
            type(artifact) is RuntimeArtifactFile for artifact in snapshot_artifacts
        ):
            raise TypeError
        artifact_paths = tuple(artifact.path for artifact in snapshot_artifacts)
        content_paths = tuple(path for path, _content in snapshot_contents)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed provider runtime artifact snapshot is malformed."
        ) from exc
    if (
        snapshot_plugin_id != activated.plugin_id
        or snapshot_revision != activated.runtime_artifact_revision
        or artifact_paths != activated.manifest.runtime_artifacts
        or content_paths != artifact_paths
    ):
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            "model.embed provider runtime artifact snapshot does not match activation."
        )
    return {artifact.path: artifact for artifact in snapshot_artifacts}


def _require_callable_in_artifact_paths(
    value: object,
    *,
    callable_kind: str,
    provider_id: str,
    artifact_paths: tuple[str, ...],
    provenance: RuntimeArtifactImportProvenance,
) -> None:
    origin_path = provenance.artifact_path_for_callable(value)
    if origin_path is None or origin_path not in artifact_paths:
        raise ModelEmbeddingProviderRuntimeArtifactFacetValidationError(
            f"model.embed provider {callable_kind} must originate from its declared runtime "
            f"artifact subset: {provider_id}."
        )
