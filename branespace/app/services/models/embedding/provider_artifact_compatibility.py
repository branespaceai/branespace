from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_runtime_artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.plugin_runtime.model_embedding_artifact_facets import (
    ModelEmbeddingProviderRuntimeArtifactFacet,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import (
    read_distinct_plugin_runtime_fallback_events,
)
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
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_MAX_PROVIDER_ACTIVATION_HISTORY = 4_096
_PROVIDER_RUNTIME_ARTIFACTS_FIELD = "provider_runtime_artifacts"
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ModelEmbeddingProviderArtifactCompatibilityError(RuntimeError):
    """Raised when an exact legacy embedding-artifact equivalence cannot be proven."""


def resolve_compatible_model_embedding_vector_space(
    *,
    app_home: Path,
    current_vector_space: ModelEmbeddingVectorSpace,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
    expected_vector_space_digest: str,
) -> ModelEmbeddingVectorSpace:
    """Resolve an exact current or host-proven legacy vector-space identity.

    Historical runtime code is never loaded. A legacy whole-runtime digest is
    admitted only when it alone reconstructs the expected vector-space digest
    and the declared embedding artifact subset is byte-identical in both
    verified content-addressed stages. The existing sealed vector-space pin
    supplies the historical provider/plugin/model binding evidence; an
    activation event proves only that its artifact leaf was then the successful
    whole-runtime fallback. Neither source is accepted as a substitute for the
    other.
    """

    try:
        current = _validate_current_vector_space(
            current_vector_space=current_vector_space,
            artifact_facet=artifact_facet,
        )
        expected_digest = _require_digest(expected_vector_space_digest)
        if current.digest == expected_digest:
            return current

        historical_revision = _exact_legacy_runtime_artifact_revision(
            app_home=app_home,
            current_vector_space=current,
            provider_plugin_id=artifact_facet.provider_plugin_id,
            current_manifest_digest=artifact_facet.activated_manifest_digest,
            expected_vector_space_digest=expected_digest,
        )
        _require_equivalent_artifact_subsets(
            app_home=app_home,
            artifact_facet=artifact_facet,
            historical_runtime_artifact_revision=historical_revision,
        )
        return _vector_space_with_provider_artifact_digest(
            current,
            historical_revision,
        )
    except ModelEmbeddingProviderArtifactCompatibilityError:
        raise
    except Exception:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        ) from None


def _validate_current_vector_space(
    *,
    current_vector_space: ModelEmbeddingVectorSpace,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
) -> ModelEmbeddingVectorSpace:
    if (
        type(current_vector_space) is not ModelEmbeddingVectorSpace
        or type(artifact_facet) is not ModelEmbeddingProviderRuntimeArtifactFacet
    ):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    current = ModelEmbeddingVectorSpace.from_payload(current_vector_space.payload)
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


def _exact_legacy_runtime_artifact_revision(
    *,
    app_home: Path,
    current_vector_space: ModelEmbeddingVectorSpace,
    provider_plugin_id: str,
    current_manifest_digest: str,
    expected_vector_space_digest: str,
) -> str:
    events = read_distinct_plugin_runtime_fallback_events(
        database_path(app_home),
        event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,),
        event_source=PLUGIN_EVENT_SOURCE,
        plugin_id=provider_plugin_id,
        current_manifest_digest=current_manifest_digest,
        limit=_MAX_PROVIDER_ACTIVATION_HISTORY + 1,
    )
    if len(events) > _MAX_PROVIDER_ACTIVATION_HISTORY:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    revisions: list[str] = []
    seen: set[str] = set()
    for event in events:
        payload = event.payload
        if (
            event.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
            or event.source != PLUGIN_EVENT_SOURCE
            or not isinstance(payload, Mapping)
            or payload.get("plugin_id") != provider_plugin_id
        ):
            continue
        raw_revision = payload.get("runtime_artifact_revision")
        if raw_revision is None:
            continue
        revision = validate_runtime_artifact_digest(
            raw_revision,
            field_name="runtime_artifact_revision",
        )
        if not _uses_legacy_whole_runtime_fallback(
            payload,
            current_manifest_digest=current_manifest_digest,
        ):
            continue
        if revision not in seen:
            seen.add(revision)
            revisions.append(revision)

    matches = tuple(
        revision
        for revision in revisions
        if _vector_space_with_provider_artifact_digest(current_vector_space, revision).digest
        == expected_vector_space_digest
    )
    if len(matches) != 1:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    return matches[0]


def _uses_legacy_whole_runtime_fallback(
    payload: Mapping[str, Any],
    *,
    current_manifest_digest: str,
) -> bool:
    manifest_digest = _require_digest(payload.get("manifest_digest"))
    current_digest = _require_digest(current_manifest_digest)
    if _PROVIDER_RUNTIME_ARTIFACTS_FIELD not in payload:
        if manifest_digest == current_digest:
            raise ModelEmbeddingProviderArtifactCompatibilityError(
                "model embedding provider artifact compatibility unavailable."
            )
        return True
    evidence = payload[_PROVIDER_RUNTIME_ARTIFACTS_FIELD]
    if type(evidence) is not FrozenJsonArray:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    if len(evidence) != 0:
        return False
    if manifest_digest == current_digest:
        raise ModelEmbeddingProviderArtifactCompatibilityError(
            "model embedding provider artifact compatibility unavailable."
        )
    return True


def _require_equivalent_artifact_subsets(
    *,
    app_home: Path,
    artifact_facet: ModelEmbeddingProviderRuntimeArtifactFacet,
    historical_runtime_artifact_revision: str,
) -> None:
    current_stage = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=artifact_facet.provider_plugin_id,
        runtime_artifact_revision=artifact_facet.runtime_artifact_revision,
    )
    historical_stage = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=artifact_facet.provider_plugin_id,
        runtime_artifact_revision=historical_runtime_artifact_revision,
    )
    current_artifacts = _exact_artifact_subset(
        current_stage.artifacts,
        artifact_paths=artifact_facet.artifact_paths,
    )
    historical_artifacts = _exact_artifact_subset(
        historical_stage.artifacts,
        artifact_paths=artifact_facet.artifact_paths,
    )
    current_digest = derive_provider_runtime_artifact_digest(
        plugin_id=artifact_facet.provider_plugin_id,
        provider_id=artifact_facet.provider_id,
        capability_name=artifact_facet.capability_name,
        artifacts=current_artifacts,
    )
    historical_digest = derive_provider_runtime_artifact_digest(
        plugin_id=artifact_facet.provider_plugin_id,
        provider_id=artifact_facet.provider_id,
        capability_name=artifact_facet.capability_name,
        artifacts=historical_artifacts,
    )
    if (
        current_artifacts != historical_artifacts
        or current_digest != artifact_facet.provider_artifact_digest
        or historical_digest != current_digest
    ):
        raise ModelEmbeddingProviderArtifactCompatibilityError(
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
    vector_space: ModelEmbeddingVectorSpace,
    provider_artifact_digest: str,
) -> ModelEmbeddingVectorSpace:
    payload: dict[str, Any] = dict(vector_space.payload)
    payload["provider_artifact_digest"] = _require_digest(provider_artifact_digest)
    return ModelEmbeddingVectorSpace.from_payload(payload)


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
