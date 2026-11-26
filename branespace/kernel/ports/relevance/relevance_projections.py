from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSnapshot
from branespace.kernel.domain.extensions.runtime import Job
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionCheckpoint,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionPromotionMetadata,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionReadinessState,
    RelevanceHostProjectionValidationError,
    validate_relevance_host_projection_lifecycle_state,
    validate_relevance_host_projection_readiness_state,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionCoordinationRecord:
    authorization: RelevanceHostProjectionJobAuthorization
    authorization_digest: str
    lifecycle_state: RelevanceHostProjectionLifecycleState
    readiness_state: RelevanceHostProjectionReadinessState
    acquisition_generation: int
    checkpoint: RelevanceHostProjectionCheckpoint
    inflight_operation: RelevanceHostProjectionOperation | None
    promotion: RelevanceHostProjectionPromotionMetadata | None
    created_at: str
    updated_at: str
    last_acquired_at: str | None
    invalidated_at: str | None
    terminal_provider_outcome: str | None = None
    terminal_provider_outcome_digest: str | None = None

    def __post_init__(self) -> None:
        if type(self.authorization) is not RelevanceHostProjectionJobAuthorization:
            raise RelevanceHostProjectionValidationError(
                "authorization must be a RelevanceHostProjectionJobAuthorization."
            )
        if self.authorization_digest != self.authorization.digest:
            raise RelevanceHostProjectionValidationError(
                "authorization digest does not match the authorization."
            )
        lifecycle = validate_relevance_host_projection_lifecycle_state(self.lifecycle_state)
        readiness = validate_relevance_host_projection_readiness_state(self.readiness_state)
        object.__setattr__(self, "lifecycle_state", lifecycle)
        object.__setattr__(self, "readiness_state", readiness)
        if (
            type(self.acquisition_generation) is not int
            or not 0 <= self.acquisition_generation <= MAX_RELEVANCE_HOST_PROJECTION_REVISION
        ):
            raise RelevanceHostProjectionValidationError(
                "acquisition generation must be a nonnegative JSON-safe integer."
            )
        if type(self.checkpoint) is not RelevanceHostProjectionCheckpoint:
            raise RelevanceHostProjectionValidationError(
                "checkpoint must be a RelevanceHostProjectionCheckpoint."
            )
        if (
            self.inflight_operation is not None
            and type(self.inflight_operation) is not RelevanceHostProjectionOperation
        ):
            raise RelevanceHostProjectionValidationError(
                "inflight_operation must be RelevanceHostProjectionOperation or None."
            )
        if (
            self.promotion is not None
            and type(self.promotion) is not RelevanceHostProjectionPromotionMetadata
        ):
            raise RelevanceHostProjectionValidationError(
                "promotion must be RelevanceHostProjectionPromotionMetadata or None."
            )
        _timestamp("created_at", self.created_at)
        _timestamp("updated_at", self.updated_at)
        _optional_timestamp("last_acquired_at", self.last_acquired_at)
        _optional_timestamp("invalidated_at", self.invalidated_at)
        terminal_outcome = self.terminal_provider_outcome
        terminal_digest = self.terminal_provider_outcome_digest
        if (terminal_outcome is None) != (terminal_digest is None) or (
            terminal_outcome is not None
            and (
                terminal_outcome not in {"not_committed", "outcome_unknown"}
                or not _is_digest(terminal_digest)
                or (
                    terminal_outcome == "not_committed"
                    and lifecycle is not RelevanceHostProjectionLifecycleState.INVALIDATED
                )
                or (
                    terminal_outcome == "outcome_unknown"
                    and lifecycle is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
                )
                or self.inflight_operation is None
            )
        ):
            raise RelevanceHostProjectionValidationError(
                "terminal provider outcome metadata is inconsistent."
            )
        if (self.acquisition_generation == 0) != (self.last_acquired_at is None):
            raise RelevanceHostProjectionValidationError(
                "acquisition generation and last-acquired time are inconsistent."
            )
        self._validate_inflight_operation()
        self._validate_state_metadata()

    @property
    def job_id(self) -> str:
        return self.authorization.job_id

    @property
    def operation_route_digest(self) -> str:
        return self.authorization.payload["operation_route_digest"]

    @property
    def maintenance_route_digest(self) -> str:
        return self.authorization.payload["maintenance_route_digest"]

    @property
    def target_generation_digest(self) -> str:
        return self.authorization.target_generation.digest

    @property
    def ranking_descriptor(self) -> RelevanceHostProjectionRankingDescriptor:
        return self.authorization.ranking_descriptor

    @property
    def facet_set(self) -> RelevanceHostProjectionFacetSet:
        return self.authorization.facet_set

    @property
    def base_generation(self) -> RelevanceHostProjectionBaseGeneration | None:
        return self.authorization.base_generation

    def as_promoted_base_generation(self) -> RelevanceHostProjectionBaseGeneration:
        if (
            self.lifecycle_state is not RelevanceHostProjectionLifecycleState.PROMOTED
            or self.promotion is None
            or self.checkpoint.provider_receipt_digest is None
        ):
            raise RelevanceHostProjectionValidationError(
                "only the current Core-promoted generation can seed a successor."
            )
        return RelevanceHostProjectionBaseGeneration(
            job_id=self.job_id,
            generation=self.authorization.target_generation.generation,
            maintenance_route_digest=self.maintenance_route_digest,
            projection_space_digest=(self.authorization.target_generation.projection_space_digest),
            target_generation_digest=self.target_generation_digest,
            ranking_descriptor_digest=self.ranking_descriptor.digest,
            checkpoint_digest=self.checkpoint.digest,
            indexed_through_revision=self.checkpoint.indexed_through_revision,
            provider_receipt_digest=self.checkpoint.provider_receipt_digest,
        )

    def _validate_inflight_operation(self) -> None:
        operation = self.inflight_operation
        if operation is None:
            return
        if (
            operation.target_generation_digest != self.target_generation_digest
            or operation.base_generation_digest
            != (None if self.base_generation is None else self.base_generation.digest)
            or operation.opening_acquisition_generation > self.acquisition_generation
            or operation.opening_checkpoint_revision != self.checkpoint.revision
            or operation.opening_target_revision > self.checkpoint.target_revision
            or operation.target_corpus_revision > self.checkpoint.target_corpus_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "in-flight operation does not match its durable projection fences."
            )
        if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
            if (
                self.base_generation is None
                or self.checkpoint.revision != 0
                or self.checkpoint.indexed_through_revision != 0
                or operation.through_revision != self.base_generation.indexed_through_revision
            ):
                raise RelevanceHostProjectionValidationError(
                    "in-flight seed operation does not match the selected base generation."
                )
            return
        if operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
            if operation.from_revision != self.checkpoint.indexed_through_revision + 1:
                raise RelevanceHostProjectionValidationError(
                    "in-flight apply operation does not start after the checkpoint."
                )
            return
        if (
            operation.from_revision != self.checkpoint.indexed_through_revision
            or operation.through_revision != self.checkpoint.indexed_through_revision
            or self.checkpoint.indexed_through_revision != operation.target_corpus_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "in-flight finalize operation does not match a complete watermark."
            )

    def _validate_state_metadata(self) -> None:
        lifecycle = self.lifecycle_state
        readiness = self.readiness_state
        if lifecycle is RelevanceHostProjectionLifecycleState.ACTIVE:
            if (
                readiness is not _unpromoted_readiness(self.checkpoint.coverage)
                or self.promotion is not None
                or self.invalidated_at is not None
            ):
                raise RelevanceHostProjectionValidationError(
                    "active projection coordination metadata is inconsistent."
                )
            return
        if lifecycle is RelevanceHostProjectionLifecycleState.PROMOTION_RESERVED:
            if (
                readiness is not RelevanceHostProjectionReadinessState.INDEXING
                or self.promotion is None
                or self.promotion.promoted_at is not None
                or self.inflight_operation is not None
                or self.invalidated_at is not None
            ):
                raise RelevanceHostProjectionValidationError(
                    "promotion-reserved coordination metadata is inconsistent."
                )
            self._validate_promotion_checkpoint()
            return
        if lifecycle is RelevanceHostProjectionLifecycleState.PROMOTED:
            if (
                readiness is not RelevanceHostProjectionReadinessState.READY
                or self.promotion is None
                or self.promotion.promoted_at is None
                or self.inflight_operation is not None
                or self.invalidated_at is not None
            ):
                raise RelevanceHostProjectionValidationError(
                    "promoted projection coordination metadata is inconsistent."
                )
            self._validate_promotion_checkpoint()
            return
        if lifecycle is RelevanceHostProjectionLifecycleState.INVALIDATED:
            if (
                readiness is not RelevanceHostProjectionReadinessState.UNAVAILABLE
                or self.invalidated_at is None
            ):
                raise RelevanceHostProjectionValidationError(
                    "invalidated projection coordination metadata is inconsistent."
                )
            if self.promotion is not None:
                self._validate_promotion_checkpoint()
            return
        if lifecycle is RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN:
            if (
                readiness is not RelevanceHostProjectionReadinessState.UNAVAILABLE
                or self.promotion is not None
                or self.invalidated_at is not None
                or self.inflight_operation is None
                or self.terminal_provider_outcome != "outcome_unknown"
            ):
                raise RelevanceHostProjectionValidationError(
                    "outcome-unknown projection coordination metadata is inconsistent."
                )
            return
        raise AssertionError(f"unsupported relevance projection lifecycle: {lifecycle!r}")

    def _validate_promotion_checkpoint(self) -> None:
        assert self.promotion is not None
        if (
            self.checkpoint.coverage is not RelevanceHostProjectionCoverageState.COMPLETE
            or self.checkpoint.settled_operation_kind
            is not RelevanceHostProjectionOperationKind.FINALIZE
            or self.checkpoint.provider_receipt_digest is None
            or self.promotion.target_generation_digest != self.target_generation_digest
            or self.promotion.ranking_descriptor_digest != self.ranking_descriptor.digest
            or self.promotion.checkpoint_digest != self.checkpoint.digest
            or self.promotion.corpus_revision != self.checkpoint.target_corpus_revision
        ):
            raise RelevanceHostProjectionValidationError(
                "promotion metadata does not match the complete target checkpoint."
            )


class RelevanceHostProjectionCoordinationStore(Protocol):
    def source_settings_at_job(
        self, *, job: Job, source_plugin_id: str
    ) -> tuple[PluginSettingsSnapshot | None, PluginSettingsSnapshot | None]:
        """Historical/current canonical endpoints in the caller's coherent snapshot.

        Validate the unique Job creation fact and current projection agreement.
        This bounded evidence read grants no current authority.
        """
        ...

    def create(
        self,
        *,
        scope: TransactionScope,
        authorization: RelevanceHostProjectionJobAuthorization,
        target_corpus_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def get(self, job_id: str) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_build_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_build_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_outcome_unknown_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_latest_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_latest_for_source(
        self,
        *,
        source_authority_id: str | None = None,
        source_corpus_id: str | None = None,
        source_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_latest_for_source_provider(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
        provider_id: str,
        provider_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_promoted_for_route(
        self,
        maintenance_route_digest: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def get_promoted_for_source(
        self,
        *,
        source_authority_id: str,
        source_corpus_id: str,
        source_plugin_id: str,
        provider_id: str,
        provider_plugin_id: str,
    ) -> RelevanceHostProjectionCoordinationRecord | None: ...

    def list_recoverable(
        self,
        *,
        limit: int,
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]: ...

    def list_unresolved_operational_records(
        self, *, after_job_id: str = "", limit: int = 100
    ) -> tuple[RelevanceHostProjectionCoordinationRecord, ...]:
        """Page retained uncertainty for observation only, without acquiring work."""
        ...

    def read_abandonment(self, record: RelevanceHostProjectionCoordinationRecord) -> Event | None:
        """Read the exact canonical retirement proof in the caller's snapshot."""
        ...

    def automatic_recovery_available(
        self, record: RelevanceHostProjectionCoordinationRecord
    ) -> bool:
        """Read a negative budget hint; a positive answer conveys no authority."""
        ...

    def claim_automatic_recovery(
        self, *, scope: TransactionScope, record: RelevanceHostProjectionCoordinationRecord
    ) -> tuple[Event | None, bool]:
        """Claim one source allowance per promotion; existing claims permit lookup only."""
        ...

    def append_abandonment(
        self,
        *,
        scope: TransactionScope,
        record: RelevanceHostProjectionCoordinationRecord,
        failure_id: str,
        failure_revision: int,
        request_digest: str,
        provider_receipt_digest: str,
        provider_runtime_artifact_digest: str,
        automatic_recovery_claim_id: str | None = None,
    ) -> Event:
        """Retain an exact confirmed retirement; preserve the original unknown effect."""
        ...

    def acquire(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def coalesce_target(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_target_revision: int,
        target_corpus_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def begin_operation(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        operation_id: str,
        operation_kind: RelevanceHostProjectionOperationKind,
        from_revision: int,
        through_revision: int,
        batch_digest: str | None,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def advance_checkpoint(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        operation_id: str,
        operation_kind: RelevanceHostProjectionOperationKind,
        batch_digest: str | None,
        indexed_through_revision: int,
        coverage: RelevanceHostProjectionCoverageState,
        ranking_descriptor: RelevanceHostProjectionRankingDescriptor,
        provider_receipt_digest: str,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def reserve_promotion(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def promote(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def invalidate(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def invalidate_after_terminal_provider_outcome(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        expected_inflight_operation: RelevanceHostProjectionOperation,
        terminal_provider_outcome: str,
        terminal_provider_outcome_digest: str,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...

    def freeze_after_unknown_provider_effect(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_lifecycle_state: RelevanceHostProjectionLifecycleState,
        expected_acquisition_generation: int,
        expected_checkpoint_revision: int,
        expected_target_revision: int,
        expected_inflight_operation: RelevanceHostProjectionOperation,
        terminal_provider_outcome_digest: str,
        now: str,
    ) -> RelevanceHostProjectionCoordinationRecord: ...


def _timestamp(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RelevanceHostProjectionValidationError(
            f"{field_name} must be a non-empty unpadded string."
        )
    return value


def _optional_timestamp(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return _timestamp(field_name, value)


def _is_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _unpromoted_readiness(
    coverage: RelevanceHostProjectionCoverageState,
) -> RelevanceHostProjectionReadinessState:
    if coverage is RelevanceHostProjectionCoverageState.PARTIAL:
        return RelevanceHostProjectionReadinessState.DEGRADED
    return RelevanceHostProjectionReadinessState.INDEXING
