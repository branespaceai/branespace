"""Closed content-free protocol for pure host-projection provider planning."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.plugins import validate_version
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionSpaceKind,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorIndexCapability

RELEVANCE_HOST_PROJECTION_PLANNER_REQUEST_SCHEMA_ID = (
    "relevance.projection.host_local.planner.request.v1"
)
RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_SCHEMA_ID = (
    "relevance.projection.host_local.planner.response.v1"
)
RELEVANCE_HOST_PROJECTION_EMBEDDING_TARGET_SCHEMA_ID = (
    "relevance.projection.host_local.embedding_target.v1"
)
RELEVANCE_HOST_PROJECTION_PLANNER_SCHEMA_VERSION = 1
RELEVANCE_HOST_PROJECTION_PLANNING_KEY_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection.planning_key.v1"
)
RELEVANCE_HOST_PROJECTION_PLANNER_REQUEST_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection.planner_request.v1"
)
RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_DIGEST_PROTOCOL = (
    "branespace.relevance_host_projection.planner_response.v1"
)

MAX_RELEVANCE_HOST_PROJECTION_ELIGIBLE_EMBEDDING_TARGETS = 64
MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS = MAX_RELEVANCE_HOST_PROJECTION_REVISION
MAX_RELEVANCE_HOST_PROJECTION_SETTINGS_BYTES = 65_536

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_AUTHORITY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)


class RelevanceHostProjectionPlannerValidationError(ValueError):
    """Raised when content-free planner facts are not exact."""


class RelevanceHostProjectionRankingIncompatible(RelevanceHostProjectionPlannerValidationError):
    """A validated current recipe differs from the exact promoted recipe.

    Only response validation raises this after checking request identity, target,
    generation and vector semantics. A provider exception is not this evidence.
    """


class RelevanceHostProjectionPlannerPhase(StrEnum):
    """Pure phases: construction selects/describes; reads only re-admit a recipe."""

    SELECT_EMBEDDING_TARGET = "select_embedding_target"
    DESCRIBE_RANKING = "describe_ranking"
    REVALIDATE_RANKING = "revalidate_ranking"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionEmbeddingTarget:
    provider_id: str
    provider_plugin_id: str
    provider_plugin_version: str
    provider_manifest_digest: str
    provider_runtime_artifact_revision: str
    provider_artifact_digest: str
    model_id: str

    def __post_init__(self) -> None:
        for field_name in ("provider_id", "provider_plugin_id"):
            _identifier(field_name, getattr(self, field_name))
        try:
            exact_version = validate_version(self.provider_plugin_version)
        except (TypeError, ValueError) as exc:
            raise RelevanceHostProjectionPlannerValidationError(
                "embedding target provider plugin version is invalid."
            ) from exc
        object.__setattr__(self, "provider_plugin_version", exact_version)
        for field_name in (
            "provider_manifest_digest",
            "provider_runtime_artifact_revision",
            "provider_artifact_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        _text("model_id", self.model_id, maximum=255)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_EMBEDDING_TARGET_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_PLANNER_SCHEMA_VERSION,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "provider_plugin_version": self.provider_plugin_version,
                "provider_manifest_digest": self.provider_manifest_digest,
                "provider_runtime_artifact_revision": (self.provider_runtime_artifact_revision),
                "provider_artifact_digest": self.provider_artifact_digest,
                "model_id": self.model_id,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionEmbeddingTarget:
        payload = _mapping(value, "embedding target")
        _exact_fields(
            payload,
            {
                "schema_id",
                "schema_version",
                "provider_id",
                "provider_plugin_id",
                "provider_plugin_version",
                "provider_manifest_digest",
                "provider_runtime_artifact_revision",
                "provider_artifact_digest",
                "model_id",
            },
            "embedding target",
        )
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_EMBEDDING_TARGET_SCHEMA_ID,
            "embedding target",
        )
        return cls(
            provider_id=payload["provider_id"],
            provider_plugin_id=payload["provider_plugin_id"],
            provider_plugin_version=payload["provider_plugin_version"],
            provider_manifest_digest=payload["provider_manifest_digest"],
            provider_runtime_artifact_revision=(payload["provider_runtime_artifact_revision"]),
            provider_artifact_digest=payload["provider_artifact_digest"],
            model_id=payload["model_id"],
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionPlannerRequest:
    phase: RelevanceHostProjectionPlannerPhase
    operation_route_digest: str
    maintenance_route_digest: str
    generation: int
    source_plugin_id: str
    source_authority_id: str
    source_corpus_id: str
    semantic_facet_set_digest: str
    provider_id: str
    provider_plugin_id: str
    provider_plugin_version: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    provider_artifact_digest: str
    route_support_digest: str
    settings_revision: str
    settings_digest: str
    validated_settings: Mapping[str, Any] = field(repr=False)
    eligible_embedding_targets: tuple[RelevanceHostProjectionEmbeddingTarget, ...] = ()
    selection_digest: str | None = None
    selected_embedding_target: RelevanceHostProjectionEmbeddingTarget | None = None
    embedding_binding_digest: str | None = None
    vector_space: ModelEmbeddingVectorSpace | None = field(default=None, repr=False)
    source_item_upper_bound: int | None = None
    expected_ranking_descriptor: RelevanceHostProjectionRankingDescriptor | None = field(
        default=None,
        repr=False,
    )
    retained_vector_space_digest: str | None = None
    storage_index_capabilities: tuple[NativeVectorIndexCapability, ...] = ()

    def __post_init__(self) -> None:
        try:
            phase = (
                self.phase
                if type(self.phase) is RelevanceHostProjectionPlannerPhase
                else RelevanceHostProjectionPlannerPhase(self.phase)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceHostProjectionPlannerValidationError(
                "planner phase is invalid."
            ) from exc
        object.__setattr__(self, "phase", phase)
        for field_name in (
            "operation_route_digest",
            "maintenance_route_digest",
            "semantic_facet_set_digest",
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "provider_artifact_digest",
            "route_support_digest",
            "settings_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        if (
            type(self.generation) is not int
            or not 1 <= self.generation <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
        ):
            raise RelevanceHostProjectionPlannerValidationError("planner generation is invalid.")
        _identifier("source_plugin_id", self.source_plugin_id)
        _authority("source_authority_id", self.source_authority_id)
        _identifier("source_corpus_id", self.source_corpus_id)
        _identifier("provider_id", self.provider_id)
        _identifier("provider_plugin_id", self.provider_plugin_id)
        try:
            exact_version = validate_version(self.provider_plugin_version)
        except (TypeError, ValueError) as exc:
            raise RelevanceHostProjectionPlannerValidationError(
                "planner provider plugin version is invalid."
            ) from exc
        object.__setattr__(self, "provider_plugin_version", exact_version)
        _text("settings_revision", self.settings_revision, maximum=255)
        settings = _frozen_settings(self.validated_settings)
        if self.settings_digest != _canonical_digest(settings):
            raise RelevanceHostProjectionPlannerValidationError(
                "planner settings digest does not match validated settings."
            )
        object.__setattr__(self, "validated_settings", settings)
        targets = self.eligible_embedding_targets
        if type(targets) is not tuple or not all(
            type(target) is RelevanceHostProjectionEmbeddingTarget for target in targets
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "eligible embedding targets are malformed."
            )
        target_digests = tuple(target.digest for target in targets)
        if target_digests != tuple(sorted(target_digests)) or len(set(target_digests)) != len(
            target_digests
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "eligible embedding targets must be uniquely sorted."
            )
        capabilities = self.storage_index_capabilities
        if (
            type(capabilities) is not tuple
            or len(capabilities) > 8
            or any(type(value) is not NativeVectorIndexCapability for value in capabilities)
        ):
            raise RelevanceHostProjectionPlannerValidationError("Storage index facts are invalid.")
        keys = tuple(value.index_kind_id for value in capabilities)
        if keys != tuple(sorted(set(keys))) or (
            capabilities
            and (
                self.phase is RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET
                or any(not value.supports(self.vector_space) for value in capabilities)
            )
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "Storage index facts differ from the space."
            )
        self._validate_phase_shape()

    def _validate_phase_shape(self) -> None:
        if self.phase is RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET:
            if not 1 <= len(self.eligible_embedding_targets) <= (
                MAX_RELEVANCE_HOST_PROJECTION_ELIGIBLE_EMBEDDING_TARGETS
            ) or any(
                value is not None
                for value in (
                    self.selection_digest,
                    self.selected_embedding_target,
                    self.embedding_binding_digest,
                    self.vector_space,
                    self.source_item_upper_bound,
                    self.expected_ranking_descriptor,
                    self.retained_vector_space_digest,
                )
            ):
                raise RelevanceHostProjectionPlannerValidationError(
                    "target-selection planner request has invalid phase fields."
                )
            return
        if self.eligible_embedding_targets:
            raise RelevanceHostProjectionPlannerValidationError(
                "ranking planner request cannot carry eligible target candidates."
            )
        _digest("selection_digest", self.selection_digest)
        target = self.selected_embedding_target
        vector_space = self.vector_space
        if type(target) is not RelevanceHostProjectionEmbeddingTarget or type(vector_space) not in (
            ModelEmbeddingVectorSpace,
            ModelMultimodalEmbeddingVectorSpace,
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "ranking planner request requires an exact embedding target and space."
            )
        _digest("embedding_binding_digest", self.embedding_binding_digest)
        if self.retained_vector_space_digest is not None:
            _digest("retained_vector_space_digest", self.retained_vector_space_digest)
            if self.retained_vector_space_digest != vector_space.digest:
                raise RelevanceHostProjectionPlannerValidationError(
                    "retained vector-space evidence does not match the exact resolved space."
                )
        vector = vector_space.payload
        if (
            vector["provider_id"] != target.provider_id
            or vector["provider_plugin_id"] != target.provider_plugin_id
            or (
                self.retained_vector_space_digest is None
                and vector["provider_artifact_digest"] != target.provider_artifact_digest
            )
            or vector["model_id"] != target.model_id
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "resolved vector space does not match the selected embedding target."
            )
        if self.phase is RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING:
            if (
                type(self.source_item_upper_bound) is not int
                or not 0
                <= self.source_item_upper_bound
                <= MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS
                or self.expected_ranking_descriptor is not None
            ):
                raise RelevanceHostProjectionPlannerValidationError(
                    "ranking-description planner request has invalid phase fields."
                )
            return
        # Revalidation deliberately carries no cardinality. It proves continued
        # admission of the promoted recipe, not the construction-time size choice.
        if (
            self.source_item_upper_bound is not None
            or type(self.expected_ranking_descriptor)
            is not RelevanceHostProjectionRankingDescriptor
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "ranking-revalidation planner request has invalid phase fields."
            )
        _require_descriptor_matches_request(self.expected_ranking_descriptor, self)

    @property
    def planning_key_digest(self) -> str:
        return _canonical_digest(
            {
                "protocol": RELEVANCE_HOST_PROJECTION_PLANNING_KEY_DIGEST_PROTOCOL,
                "operation_route_digest": self.operation_route_digest,
                "maintenance_route_digest": self.maintenance_route_digest,
                "generation": self.generation,
                "source_plugin_id": self.source_plugin_id,
                "source_authority_id": self.source_authority_id,
                "source_corpus_id": self.source_corpus_id,
                "semantic_facet_set_digest": self.semantic_facet_set_digest,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "provider_plugin_version": self.provider_plugin_version,
                "activated_manifest_digest": self.activated_manifest_digest,
                "runtime_artifact_revision": self.runtime_artifact_revision,
                "provider_artifact_digest": self.provider_artifact_digest,
                "route_support_digest": self.route_support_digest,
                "settings_revision": self.settings_revision,
                "settings_digest": self.settings_digest,
            }
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_PLANNER_REQUEST_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_PLANNER_SCHEMA_VERSION,
                "phase": self.phase.value,
                "operation_route_digest": self.operation_route_digest,
                "maintenance_route_digest": self.maintenance_route_digest,
                "generation": self.generation,
                "source_plugin_id": self.source_plugin_id,
                "source_authority_id": self.source_authority_id,
                "source_corpus_id": self.source_corpus_id,
                "semantic_facet_set_digest": self.semantic_facet_set_digest,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "provider_plugin_version": self.provider_plugin_version,
                "activated_manifest_digest": self.activated_manifest_digest,
                "runtime_artifact_revision": self.runtime_artifact_revision,
                "provider_artifact_digest": self.provider_artifact_digest,
                "route_support_digest": self.route_support_digest,
                "settings_revision": self.settings_revision,
                "settings_digest": self.settings_digest,
                "validated_settings": self.validated_settings,
                "eligible_embedding_targets": [
                    target.payload for target in self.eligible_embedding_targets
                ],
                "selection_digest": self.selection_digest,
                "selected_embedding_target": (
                    None
                    if self.selected_embedding_target is None
                    else self.selected_embedding_target.payload
                ),
                "embedding_binding_digest": self.embedding_binding_digest,
                "vector_space": (None if self.vector_space is None else self.vector_space.payload),
                "source_item_upper_bound": self.source_item_upper_bound,
                "storage_index_capabilities": [
                    value.payload for value in self.storage_index_capabilities
                ],
                "expected_ranking_descriptor": (
                    None
                    if self.expected_ranking_descriptor is None
                    else self.expected_ranking_descriptor.payload
                ),
                # Ordinary v1 requests retain their closed payload and digest.
                **(
                    {"retained_vector_space_digest": self.retained_vector_space_digest}
                    if self.retained_vector_space_digest is not None
                    else {}
                ),
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(
            {
                "protocol": RELEVANCE_HOST_PROJECTION_PLANNER_REQUEST_DIGEST_PROTOCOL,
                "request": self.payload,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionPlannerResponse:
    phase: RelevanceHostProjectionPlannerPhase
    request_digest: str
    planning_key_digest: str
    selected_embedding_target: RelevanceHostProjectionEmbeddingTarget
    ranking_descriptor: RelevanceHostProjectionRankingDescriptor | None = field(
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        try:
            phase = (
                self.phase
                if type(self.phase) is RelevanceHostProjectionPlannerPhase
                else RelevanceHostProjectionPlannerPhase(self.phase)
            )
        except (TypeError, ValueError) as exc:
            raise RelevanceHostProjectionPlannerValidationError(
                "planner response phase is invalid."
            ) from exc
        object.__setattr__(self, "phase", phase)
        _digest("request_digest", self.request_digest)
        _digest("planning_key_digest", self.planning_key_digest)
        if type(self.selected_embedding_target) is not RelevanceHostProjectionEmbeddingTarget:
            raise RelevanceHostProjectionPlannerValidationError(
                "planner response embedding target is invalid."
            )
        if (phase is RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET) != (
            self.ranking_descriptor is None
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "planner response ranking descriptor does not match its phase."
            )
        if (
            self.ranking_descriptor is not None
            and type(self.ranking_descriptor) is not RelevanceHostProjectionRankingDescriptor
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "planner response ranking descriptor is invalid."
            )

    def validate_for(
        self,
        request: RelevanceHostProjectionPlannerRequest,
    ) -> RelevanceHostProjectionPlannerResponse:
        if (
            type(request) is not RelevanceHostProjectionPlannerRequest
            or self.phase is not request.phase
            or self.request_digest != request.digest
            or self.planning_key_digest != request.planning_key_digest
        ):
            raise RelevanceHostProjectionPlannerValidationError(
                "planner response does not match its exact request."
            )
        if request.phase is RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET:
            if self.selected_embedding_target not in request.eligible_embedding_targets:
                raise RelevanceHostProjectionPlannerValidationError(
                    "planner selected an ineligible embedding target."
                )
            return self
        if self.selected_embedding_target != request.selected_embedding_target:
            raise RelevanceHostProjectionPlannerValidationError(
                "planner changed the selected embedding target."
            )
        assert self.ranking_descriptor is not None
        _require_descriptor_matches_request(self.ranking_descriptor, request)
        if (
            request.phase is RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING
            and self.ranking_descriptor != request.expected_ranking_descriptor
        ):
            raise RelevanceHostProjectionRankingIncompatible(
                "planner no longer admits the promoted ranking descriptor."
            )
        return self

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_PLANNER_SCHEMA_VERSION,
                "phase": self.phase.value,
                "request_digest": self.request_digest,
                "planning_key_digest": self.planning_key_digest,
                "selected_embedding_target": self.selected_embedding_target.payload,
                "ranking_descriptor": (
                    None if self.ranking_descriptor is None else self.ranking_descriptor.payload
                ),
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(
            {
                "protocol": RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_DIGEST_PROTOCOL,
                "response": self.payload,
            }
        )

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionPlannerResponse:
        payload = _mapping(value, "planner response")
        _exact_fields(
            payload,
            {
                "schema_id",
                "schema_version",
                "phase",
                "request_digest",
                "planning_key_digest",
                "selected_embedding_target",
                "ranking_descriptor",
            },
            "planner response",
        )
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_SCHEMA_ID,
            "planner response",
        )
        descriptor = payload["ranking_descriptor"]
        return cls(
            phase=payload["phase"],
            request_digest=payload["request_digest"],
            planning_key_digest=payload["planning_key_digest"],
            selected_embedding_target=(
                RelevanceHostProjectionEmbeddingTarget.from_payload(
                    payload["selected_embedding_target"]
                )
            ),
            ranking_descriptor=(
                None
                if descriptor is None
                else RelevanceHostProjectionRankingDescriptor.from_payload(descriptor)
            ),
        )


def _require_descriptor_matches_request(
    descriptor: RelevanceHostProjectionRankingDescriptor,
    request: RelevanceHostProjectionPlannerRequest,
) -> None:
    vector = request.vector_space
    if (
        type(descriptor) is not RelevanceHostProjectionRankingDescriptor
        or type(vector) not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or descriptor.index_generation != request.generation
        or descriptor.projection_space_kind is not RelevanceHostProjectionSpaceKind.VECTOR
        or descriptor.vector_space_digest != vector.digest
        or descriptor.metric != vector.payload["distance_metric"]
        or descriptor.normalization != vector.payload["normalization"]
        or descriptor.dimensions != vector.dimensions
    ):
        raise RelevanceHostProjectionPlannerValidationError(
            "planner ranking descriptor does not match the resolved vector space."
        )


def _frozen_settings(value: object) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RelevanceHostProjectionPlannerValidationError(
            "validated provider settings are invalid."
        )
    try:
        compatible = to_json_compatible(value)
        encoded = canonical_json_bytes(compatible)
    except (JsonValueValidationError, TypeError, UnicodeError, ValueError) as exc:
        raise RelevanceHostProjectionPlannerValidationError(
            "validated provider settings are invalid."
        ) from exc
    if type(compatible) is not dict or len(encoded) > MAX_RELEVANCE_HOST_PROJECTION_SETTINGS_BYTES:
        raise RelevanceHostProjectionPlannerValidationError(
            "validated provider settings are invalid."
        )
    return freeze_json_like(compatible)


def _mapping(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} must be an object.")
    return dict(value)


def _exact_fields(value: Mapping[str, Any], expected: set[str], field_name: str) -> None:
    if set(value) != expected:
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} fields are not exact.")


def _schema(value: Mapping[str, Any], expected: str, field_name: str) -> None:
    if (
        value["schema_id"] != expected
        or type(value["schema_version"]) is not int
        or value["schema_version"] != RELEVANCE_HOST_PROJECTION_PLANNER_SCHEMA_VERSION
    ):
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} schema is invalid.")


def _canonical_digest(value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} is invalid.")
    return value


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} is invalid.")
    return value


def _authority(field_name: str, value: object) -> str:
    if type(value) is not str or _AUTHORITY_PATTERN.fullmatch(value) is None:
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} is invalid.")
    return value


def _text(field_name: str, value: object, *, maximum: int) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8", errors="strict")) > maximum
    ):
        raise RelevanceHostProjectionPlannerValidationError(f"{field_name} is invalid.")
    return value


__all__ = (
    "MAX_RELEVANCE_HOST_PROJECTION_ELIGIBLE_EMBEDDING_TARGETS",
    "MAX_RELEVANCE_HOST_PROJECTION_SETTINGS_BYTES",
    "MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS",
    "RELEVANCE_HOST_PROJECTION_EMBEDDING_TARGET_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_PLANNER_REQUEST_SCHEMA_ID",
    "RELEVANCE_HOST_PROJECTION_PLANNER_RESPONSE_SCHEMA_ID",
    "RelevanceHostProjectionEmbeddingTarget",
    "RelevanceHostProjectionPlannerPhase",
    "RelevanceHostProjectionPlannerRequest",
    "RelevanceHostProjectionPlannerResponse",
    "RelevanceHostProjectionPlannerValidationError",
    "RelevanceHostProjectionRankingIncompatible",
)
