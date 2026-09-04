from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.relevance._host_projection_common import (
    RELEVANCE_HOST_PROJECTION_CHECKPOINT_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
    _canonical_digest,
    _digest,
    _exact_fields,
    _nonnegative_revision,
    _object,
    _positive_revision,
    _schema,
    _timestamp,
    _uuid,
    validate_relevance_host_projection_coverage_state,
    validate_relevance_host_projection_operation_kind,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_OPERATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_kind",
        "opening_acquisition_generation",
        "opening_checkpoint_revision",
        "opening_target_revision",
        "target_generation_digest",
        "base_generation_digest",
        "target_corpus_revision",
        "from_revision",
        "through_revision",
        "batch_digest",
        "opened_at",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionOperation:
    operation_id: str
    operation_kind: RelevanceHostProjectionOperationKind
    opening_acquisition_generation: int
    opening_checkpoint_revision: int
    opening_target_revision: int
    target_generation_digest: str
    base_generation_digest: str | None
    target_corpus_revision: int
    from_revision: int
    through_revision: int
    batch_digest: str | None
    opened_at: str

    def __post_init__(self) -> None:
        _uuid("operation_id", self.operation_id)
        kind = validate_relevance_host_projection_operation_kind(self.operation_kind)
        object.__setattr__(self, "operation_kind", kind)
        _positive_revision(
            "opening acquisition generation",
            self.opening_acquisition_generation,
        )
        _nonnegative_revision(
            "opening checkpoint revision",
            self.opening_checkpoint_revision,
        )
        _nonnegative_revision("opening target revision", self.opening_target_revision)
        _digest("target_generation_digest", self.target_generation_digest)
        if self.base_generation_digest is not None:
            _digest("base_generation_digest", self.base_generation_digest)
        _nonnegative_revision("target corpus revision", self.target_corpus_revision)
        _nonnegative_revision("from revision", self.from_revision)
        _nonnegative_revision("through revision", self.through_revision)
        _timestamp("opened_at", self.opened_at)
        if kind is RelevanceHostProjectionOperationKind.SEED:
            if self.from_revision != 0 or self.batch_digest is not None:
                raise RelevanceHostProjectionValidationError(
                    "seed operation must clone from revision zero without a batch."
                )
            return
        if kind is RelevanceHostProjectionOperationKind.APPLY:
            if (
                self.from_revision == 0
                or self.through_revision < self.from_revision
                or self.through_revision > self.target_corpus_revision
                or self.batch_digest is None
            ):
                raise RelevanceHostProjectionValidationError(
                    "apply operation range and batch digest are invalid."
                )
            _digest("batch_digest", self.batch_digest)
            return
        if (
            self.from_revision != self.target_corpus_revision
            or self.through_revision != self.target_corpus_revision
            or self.batch_digest is not None
        ):
            raise RelevanceHostProjectionValidationError(
                "finalize operation must seal the target watermark without a batch."
            )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "operation_id": self.operation_id,
                "operation_kind": self.operation_kind.value,
                "opening_acquisition_generation": self.opening_acquisition_generation,
                "opening_checkpoint_revision": self.opening_checkpoint_revision,
                "opening_target_revision": self.opening_target_revision,
                "target_generation_digest": self.target_generation_digest,
                "base_generation_digest": self.base_generation_digest,
                "target_corpus_revision": self.target_corpus_revision,
                "from_revision": self.from_revision,
                "through_revision": self.through_revision,
                "batch_digest": self.batch_digest,
                "opened_at": self.opened_at,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionOperation:
        payload = _object(value, "host projection operation")
        _exact_fields(payload, _OPERATION_FIELDS, "host projection operation")
        _schema(
            payload,
            RELEVANCE_HOST_PROJECTION_OPERATION_SCHEMA_ID,
            "host projection operation",
        )
        return cls(
            operation_id=payload["operation_id"],
            operation_kind=payload["operation_kind"],
            opening_acquisition_generation=payload["opening_acquisition_generation"],
            opening_checkpoint_revision=payload["opening_checkpoint_revision"],
            opening_target_revision=payload["opening_target_revision"],
            target_generation_digest=payload["target_generation_digest"],
            base_generation_digest=payload["base_generation_digest"],
            target_corpus_revision=payload["target_corpus_revision"],
            from_revision=payload["from_revision"],
            through_revision=payload["through_revision"],
            batch_digest=payload["batch_digest"],
            opened_at=payload["opened_at"],
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionCheckpoint:
    revision: int
    target_revision: int
    target_corpus_revision: int
    indexed_through_revision: int
    coverage: RelevanceHostProjectionCoverageState
    settled_operation_id: str | None
    settled_operation_kind: RelevanceHostProjectionOperationKind | None
    settled_batch_digest: str | None
    provider_receipt_digest: str | None

    def __post_init__(self) -> None:
        _nonnegative_revision("checkpoint revision", self.revision)
        _nonnegative_revision("target revision", self.target_revision)
        _nonnegative_revision("target corpus revision", self.target_corpus_revision)
        _nonnegative_revision("indexed-through revision", self.indexed_through_revision)
        if self.indexed_through_revision > self.target_corpus_revision:
            raise RelevanceHostProjectionValidationError(
                "indexed-through revision cannot exceed target corpus revision."
            )
        coverage = validate_relevance_host_projection_coverage_state(self.coverage)
        object.__setattr__(self, "coverage", coverage)
        if coverage is RelevanceHostProjectionCoverageState.COMPLETE:
            if self.indexed_through_revision != self.target_corpus_revision:
                raise RelevanceHostProjectionValidationError(
                    "complete coverage requires the indexed-through target revision."
                )
        elif (
            coverage is RelevanceHostProjectionCoverageState.LAGGING
            and self.indexed_through_revision >= self.target_corpus_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "lagging coverage requires an unapplied target revision."
            )
        settled_values = (
            self.settled_operation_id,
            self.settled_operation_kind,
            self.provider_receipt_digest,
        )
        if all(value is None for value in settled_values):
            if self.settled_batch_digest is not None:
                raise RelevanceHostProjectionValidationError(
                    "checkpoint settlement metadata is inconsistent."
                )
        elif any(value is None for value in settled_values):
            raise RelevanceHostProjectionValidationError(
                "checkpoint settlement metadata is inconsistent."
            )
        else:
            assert self.settled_operation_id is not None
            assert self.settled_operation_kind is not None
            assert self.provider_receipt_digest is not None
            _uuid("settled_operation_id", self.settled_operation_id)
            kind = validate_relevance_host_projection_operation_kind(self.settled_operation_kind)
            object.__setattr__(self, "settled_operation_kind", kind)
            _digest("provider_receipt_digest", self.provider_receipt_digest)
            if kind is RelevanceHostProjectionOperationKind.APPLY:
                if self.settled_batch_digest is None:
                    raise RelevanceHostProjectionValidationError(
                        "apply checkpoint requires its settled batch digest."
                    )
                _digest("settled_batch_digest", self.settled_batch_digest)
            elif self.settled_batch_digest is not None:
                raise RelevanceHostProjectionValidationError(
                    "non-apply checkpoint cannot carry a settled batch digest."
                )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_CHECKPOINT_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "revision": self.revision,
                "target_revision": self.target_revision,
                "target_corpus_revision": self.target_corpus_revision,
                "indexed_through_revision": self.indexed_through_revision,
                "coverage": self.coverage.value,
                "settled_operation_id": self.settled_operation_id,
                "settled_operation_kind": (
                    None
                    if self.settled_operation_kind is None
                    else self.settled_operation_kind.value
                ),
                "settled_batch_digest": self.settled_batch_digest,
                "provider_receipt_digest": self.provider_receipt_digest,
            }
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionPromotionMetadata:
    target_generation_digest: str
    ranking_descriptor_digest: str
    checkpoint_digest: str
    corpus_revision: int
    reserved_at: str
    promoted_at: str | None

    def __post_init__(self) -> None:
        _digest("target_generation_digest", self.target_generation_digest)
        _digest("ranking_descriptor_digest", self.ranking_descriptor_digest)
        _digest("checkpoint_digest", self.checkpoint_digest)
        _nonnegative_revision("promotion corpus revision", self.corpus_revision)
        _timestamp("reserved_at", self.reserved_at)
        if self.promoted_at is not None:
            _timestamp("promoted_at", self.promoted_at)
