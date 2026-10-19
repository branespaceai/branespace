from __future__ import annotations

import re
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.runtime.facets.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_provider_runtime_artifact_digest,
    validate_runtime_artifact_digest,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

_MAX_PROVIDER_ACTIVATION_HISTORY = 4_096
_PROVIDER_RUNTIME_ARTIFACTS_FIELD = "provider_runtime_artifacts"
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ModelEmbeddingProviderArtifactCompatibilityError(RuntimeError):
    """Raised when historical embedding semantics and provenance cannot be proven."""


def resolve_compatible_model_embedding_vector_space(
    *,
    app_home: Path,
    runtime_snapshot: PluginRuntimeLoadingResult,
    current_vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
    expected_vector_space_digest: str,
    _history_reader=None,
) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
    """Preserve a proven historical descriptor with unchanged provider semantics.

    Runtime integrity is checked independently. Provider/plugin, model revision,
    dimensions, modalities, pairings, preprocessing, encoding, normalization and metric must match;
    only executable provenance may differ. Historical code is never imported.
    """

    try:
        read_history = _runtime_history_reader(app_home, runtime_snapshot, _history_reader)
        current = _validate_current_vector_space(
            current_vector_space=current_vector_space,
            artifact_facet=artifact_facet,
        )
        expected_digest = _require_digest(expected_vector_space_digest)
        if current.digest == expected_digest:
            return current

        verify_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=artifact_facet.provider_plugin_id,
            runtime_artifact_revision=artifact_facet.runtime_artifact_revision,
        )
        return _historical_compatible_space(
            app_home=app_home,
            current=current,
            artifact_facet=artifact_facet,
            expected_digest=expected_digest,
            _history_reader=read_history,
        )
    except ModelEmbeddingProviderArtifactCompatibilityError:
        raise
    except Exception:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        ) from None


def _runtime_history_reader(app_home, runtime_snapshot, borrowed_reader):
    """Read through the captured publication; only an owned transport is closed here."""
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise _unavailable()
    publication = runtime_snapshot._publication_metadata
    if (
        type(publication) is not RuntimePublicationMetadata
        or publication.home != resolve_home(app_home)
        or publication.storage_provider is None
        or type(publication.history) is not CoreHistoryAdmission
        or (publication.cursor.store_id, publication.cursor.history_id)
        != (publication.history.identity.store_id, publication.history.history_id)
        or not runtime_snapshot.active_capabilities.sealed
    ):
        raise _unavailable()

    def read(**selectors):
        if runtime_snapshot._publication_metadata is not publication:
            raise _unavailable()
        if borrowed_reader is not None:
            result = borrowed_reader(**selectors)
        else:
            with closing(publication.storage_provider.preparation_reader()) as reader:
                result = reader.read_runtime_history(cursor=publication.cursor, **selectors)
        if runtime_snapshot._publication_metadata is not publication:
            raise _unavailable()
        return result

    return read


def _validate_current_vector_space(
    *,
    current_vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
    if (
        type(current_vector_space)
        not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(artifact_facet) is not ModelEmbeddingProviderRuntimeArtifactFacet
    ):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    current = type(current_vector_space).from_payload(current_vector_space.payload)
    payload = current.payload
    if (
        artifact_facet.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or payload["provider_id"] != artifact_facet.provider_id
        or payload["provider_plugin_id"] != artifact_facet.provider_plugin_id
        or payload["provider_artifact_digest"] != artifact_facet.provider_artifact_digest
    ):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    return current


def _historical_compatible_space(
    *,
    app_home: Path,
    current: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
    expected_digest: str,
    _history_reader,
) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
    events = _history_reader(
        event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,),
        event_source=PLUGIN_EVENT_SOURCE,
        plugin_id=artifact_facet.provider_plugin_id,
        current_manifest_digest=artifact_facet.activated_manifest_digest,
        limit=_MAX_PROVIDER_ACTIVATION_HISTORY + 1,
        include_scoped=True,
        current_fallback_runtime_artifact_revision=(
            artifact_facet.runtime_artifact_revision
            if artifact_facet.provider_artifact_digest == artifact_facet.runtime_artifact_revision
            else None
        ),
    )
    if len(events) > _MAX_PROVIDER_ACTIVATION_HISTORY:
        raise _unavailable()
    matches: dict[str, ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace] = {}
    for event in events:
        payload = event.payload
        if (
            event.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
            or event.source != PLUGIN_EVENT_SOURCE
            or not isinstance(payload, Mapping)
            or payload.get("plugin_id") != artifact_facet.provider_plugin_id
        ):
            raise _unavailable()
        raw_revision = payload.get("runtime_artifact_revision")
        if raw_revision is None:
            continue
        revision = validate_runtime_artifact_digest(
            raw_revision, field_name="runtime_artifact_revision"
        )
        _require_digest(payload.get("manifest_digest"))
        declarations = payload.get(_PROVIDER_RUNTIME_ARTIFACTS_FIELD)
        artifact_digest = revision
        if declarations is not None and type(declarations) is not FrozenJsonArray:
            raise _unavailable()
        if declarations:
            seen: set[tuple[str, str]] = set()
            selected = None
            for declaration in declarations:
                if not isinstance(declaration, Mapping) or set(declaration) != {
                    "provider_id",
                    "capability_name",
                    "artifact_paths",
                }:
                    raise _unavailable()
                identity = (declaration["provider_id"], declaration["capability_name"])
                if any(type(value) is not str or not value for value in identity):
                    raise _unavailable()
                if identity in seen:
                    raise _unavailable()
                seen.add(identity)
                if identity == (artifact_facet.provider_id, MODEL_EMBED_CAPABILITY_NAME):
                    selected = declaration
            if selected is None:
                continue
            stage = verify_plugin_runtime_artifact_stage(
                app_home=app_home,
                plugin_id=artifact_facet.provider_plugin_id,
                runtime_artifact_revision=revision,
            )
            paths = selected["artifact_paths"]
            if type(paths) is not FrozenJsonArray or not paths:
                raise _unavailable()
            artifact_digest = derive_provider_runtime_artifact_digest(
                plugin_id=artifact_facet.provider_plugin_id,
                provider_id=artifact_facet.provider_id,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                artifacts=_exact_artifact_subset(stage.artifacts, artifact_paths=tuple(paths)),
            )
        candidate = _vector_space_with_provider_artifact_digest(current, artifact_digest)
        if candidate.digest != expected_digest:
            continue
        # A legacy whole-runtime candidate also requires intact historical bytes.
        verify_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=artifact_facet.provider_plugin_id,
            runtime_artifact_revision=revision,
        )
        matches[candidate.digest] = candidate
    if len(matches) != 1:
        raise _unavailable()
    return next(iter(matches.values()))


def _unavailable() -> ModelEmbeddingProviderArtifactCompatibilityError:
    return ModelEmbeddingProviderArtifactCompatibilityError(
        "model embedding provider artifact compatibility unavailable."
    )


def _exact_artifact_subset(
    artifacts: tuple[RuntimeArtifactFile, ...],
    *,
    artifact_paths: tuple[str, ...],
) -> tuple[RuntimeArtifactFile, ...]:
    if type(artifacts) is not tuple or any(
        type(artifact) is not RuntimeArtifactFile for artifact in artifacts
    ):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    artifacts_by_path = {artifact.path: artifact for artifact in artifacts}
    if len(artifacts_by_path) != len(artifacts):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    try:
        return tuple(artifacts_by_path[path] for path in artifact_paths)
    except KeyError:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        ) from None


def _vector_space_with_provider_artifact_digest(
    vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace,
    provider_artifact_digest: str,
) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
    payload: dict[str, Any] = dict(vector_space.payload)
    payload["provider_artifact_digest"] = _require_digest(provider_artifact_digest)
    return type(vector_space).from_payload(payload)


def _require_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    digest = value if type(value) is str else str.__str__(value)
    if type(digest) is not str or _SHA256_DIGEST_PATTERN.fullmatch(digest) is None:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    return digest
