"""Closed host/provider protocol for one relevance projection operation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..persistence.projections import projection_storage_snapshot
from ..persistence.provider_state import SelectedProjectionStateController
from ..runtime.worker_context import (
    RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
    RelevanceHostProjectionWorkerOperationBindingContext,
    _seal_relevance_host_projection_worker_context,
    _validated_base_generation_handoff,
)
from ..sources.canonical import is_message_source
from ..sources.message_images import require_message_image_material_authority
from .authorization import (
    require_relevance_host_projection_maintenance_authorization,
)
from .contracts import (
    RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_PROVIDER_RECOVERY_OUTCOME_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID,
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionOperation,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
    _canonical_digest,
    embedding_revalidation,
)
from .planning import RelevanceHostProjectionPlanner

_REQUEST_COMMON_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_digest",
        "phase",
        "operation_kind",
        "operation_route_digest",
        "maintenance_route_digest",
        "maintenance_authority_scope_digest",
        "source_authority_id",
        "authority_binding_digest",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "target_authority_id",
        "source_plugin_id",
        "corpus_id",
        "provider_runtime_artifact_digest",
        "canonical_corpus_revision",
        "target_generation",
        "target_generation_digest",
        "base_generation",
        "base_generation_digest",
        "ranking_descriptor",
    }
)
_RECEIPT_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_kind",
        "batch_digest",
        "target_generation",
        "target_generation_digest",
        "canonical_corpus_revision",
        "indexed_through_revision",
        "coverage",
        "readiness",
        "ranking_descriptor",
    }
)
_RECOVERY_OUTCOME_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "outcome",
        "operation_state",
        "recovery_request_digest",
        "operation_digest",
        "operation_route_digest",
        "maintenance_route_digest",
        "target_generation_digest",
        "ranking_descriptor_digest",
    }
)
_CORE_EFFECT_UNRESOLVED_SCHEMA_ID = "relevance.projection.host_local.core_effect_unresolved.v1"
_CORE_EFFECT_UNRESOLVED_REASONS = frozenset(
    {"provider_recovery_authority_unavailable", "provider_recovery_proof_invalid"}
)


class RelevanceHostProjectionWorkerProofInvalid(RelevanceHostProjectionMaintenanceUnavailable):
    """Raised only after a worker returned an invalid receipt or recovery proof."""


class RelevanceHostProjectionWorkerInvoker:
    """Invoke one exact worker while keeping recovery free of model authority."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        planner: RelevanceHostProjectionPlanner,
        vault: SecretVault | None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(
            Path(root).expanduser().resolve() for root in plugin_source_roots
        )
        self._mounted_runtime = mounted_runtime
        self._planner = planner
        self._storage = planner._storage
        self._vault = vault

    def invoke(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        request: RelevanceHostProjectionWorkerRequest,
        require_exact_target: bool,
        retirement_lookup: bool = False,
    ) -> ValidatedRelevanceHostProjectionReceipt | ValidatedRelevanceHostProjectionRecoveryOutcome:
        recovery = type(prepared) is PreparedRelevanceHostProjectionRecovery
        retirement = request.payload["phase"] == "abandon_generation"
        if retirement_lookup and not retirement:
            raise ValueError("retirement lookup requires an abandonment request")
        if recovery != (request.payload["phase"] in {"recover_receipt", "abandon_generation"}):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance projection worker phase is unavailable"
            )
        self._require_operation_current(
            record=record,
            prepared=prepared,
            operation=operation,
            require_exact_target=require_exact_target,
            retirement=retirement,
        )
        handoff = _base_generation_handoff(
            record=record,
            prepared=prepared,
            operation=operation,
            phase=request.payload["phase"],
            storage=self._storage,
        )
        if request.payload.get("base_generation_handoff") != handoff:
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation handoff changed")
        if retirement:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "selected-storage generation retirement is not available"
            )

        def require_current() -> None:
            self._require_operation_current(
                record=record,
                prepared=prepared,
                operation=operation,
                require_exact_target=require_exact_target,
                retirement=retirement,
            )
            require_material_authority()

        def require_material_authority(selected=None) -> None:
            # A retained batch is no authority to disclose a now-unowned resource.
            # Recovery-only requests carry no items and gain no content access.
            with (
                projection_storage_snapshot(storage=self._storage)
                if selected is None
                else nullcontext(selected)
            ) as storage:
                for item, tombstone in (
                    *((item, False) for item in request.payload.get("items", ())),
                    *((item, True) for item in request.payload.get("tombstones", ())),
                ):
                    identity = item["target"]["brane_id"]
                    if is_message_source(prepared.source):
                        message = storage.source.messages.get(identity)
                        if message is None:
                            raise RelevanceHostProjectionMaintenanceUnavailable(
                                "relevance source authority is unavailable"
                            )
                        storage.source.require_message_material_authority(
                            message, tombstone=tombstone
                        )
                        if not tombstone:
                            require_message_image_material_authority(
                                storage.source,
                                source=message,
                                item=item,
                                declaration=prepared.source,
                            )
                    else:
                        storage.source.require_owned_record(identity)

        def require_database_effect_current(selected=None) -> None:
            # The full source/provider/ranking plan is fenced before provider
            # dispatch, around every embedding egress, and before receipt
            # release. Selected-database provider effects need the cheaper exact
            # durable-operation and maintenance-grant fence so transaction
            # count cannot multiply catalog/model-plan reconstruction cost.
            self._require_operation_authority_current(
                record=record,
                prepared=prepared,
                operation=operation,
                retirement=retirement,
                selected=selected,
            )

        def require_embedding_current() -> None:
            require_database_effect_current()
            require_material_authority()

        vector_space = (
            None
            if recovery
            else prepared.provider_plan.document_embedding_child.binding.vector_space
        )
        allowed_vectors = []
        with projection_storage_snapshot(storage=self._storage) as storage:
            require_material_authority(storage)
            for item in request.payload.get("items", ()):
                if (
                    not is_message_source(prepared.source)
                    or item["facet"]["facet_id"] != "message.text"
                    or "document_text" not in item
                ):
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "selected-storage vector facet is not available"
                    )
                message = storage.source.messages.get(item["target"]["brane_id"])
                if message is None or message.reference != item["target"]:
                    raise RelevanceHostProjectionMaintenanceUnavailable("message source changed")
                allowed_vectors.append(
                    MessageVectorCandidate(message.message_id, ObjectId(message.content_object_id))
                )

        def require_selected_current(session):
            selected = self._storage.bind_session(session)
            require_database_effect_current(selected)
            require_material_authority(selected)

        database = SelectedProjectionStateController(
            provider=self._storage.provider,
            history=self._storage.history,
            record=record,
            request_digest=request.digest,
            phase="recover_receipt" if recovery else "execute",
            require_current=require_selected_current,
            vector_space=vector_space,
            allowed_vectors=tuple(allowed_vectors),
        )
        binding = RelevanceHostProjectionWorkerOperationBindingContext(
            schema_id=RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
            schema_version=1,
            operation_id=operation.operation_id,
            operation_digest=operation.digest,
            job_id=record.job_id,
            operation_kind=operation.operation_kind.value,
            operation_route_digest=record.operation_route_digest,
            maintenance_route_digest=record.maintenance_route_digest,
            maintenance_authority_scope_digest=record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
            source_authority_id=record.authorization.payload["source_authority_id"],
            authority_binding_digest=prepared.source_coordinate.authority_binding_digest,
            privacy_scope_digest=record.authorization.payload["privacy_scope_digest"],
            tenant_scope_digest=record.authorization.payload["tenant_scope_digest"],
            target_authority_id=prepared.target_authority_id,
            source_corpus_id=record.authorization.payload["source_corpus_id"],
            source_plugin_id=record.authorization.payload["source_plugin_id"],
            provider_id=record.authorization.payload["provider_id"],
            provider_plugin_id=record.authorization.payload["provider_plugin_id"],
            provider_runtime_artifact_digest=record.authorization.payload[
                "provider_runtime_artifact_digest"
            ],
            worker_facet_id=prepared.worker.worker_facet_id,
            target_generation_digest=record.target_generation_digest,
            base_generation=record.base_generation,
            base_generation_digest=(
                None if record.base_generation is None else record.base_generation.digest
            ),
            target_corpus_revision=operation.target_corpus_revision,
            from_revision=operation.from_revision,
            through_revision=operation.through_revision,
            batch_digest=operation.batch_digest,
            base_generation_handoff=handoff,
        )

        def embed_documents(
            *,
            text_inputs: tuple[str, ...] = (),
            material_inputs: tuple | None = None,
            before_dispatch: Callable[[], None] | None = None,
        ) -> Any:
            if recovery or type(prepared) is not PreparedRelevanceHostProjection:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance document embedding is unavailable"
                )
            require_current()
            database.require_outside_transaction()
            if material_inputs is None and text_inputs != tuple(
                item["document_text"] for item in request.payload.get("items", ())
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable("text batch changed")
            if material_inputs is not None:
                expected = tuple(
                    item.get(
                        "document_material", {"type": "text", "text": item.get("document_text")}
                    )
                    for item in request.payload.get("items", ())
                )
                if (
                    not expected
                    or text_inputs
                    or _canonical_digest({"input": list(material_inputs)})
                    != _canonical_digest({"input": list(expected)})
                ):
                    raise RelevanceHostProjectionMaintenanceUnavailable("material batch changed")

            def prepare_dispatch() -> None:
                require_embedding_current()
                if before_dispatch is not None:
                    before_dispatch()
                require_embedding_current()

            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                _mounted_runtime=self._mounted_runtime,
                plugin_source_roots=self._plugin_source_roots,
                child=prepared.provider_plan.document_embedding_child,
                text_inputs=text_inputs,
                material_inputs=material_inputs,
                command_origin=INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
                vault=self._vault,
                # The child sink rechecks its exact model/runtime grant. Keep
                # operation, maintenance and resource ownership current at the
                # actual model boundary, after any intervening preparation.
                pre_provider_revalidation=lambda: embedding_revalidation(require_embedding_current),
                before_provider_dispatch=prepare_dispatch,
            )
            if result.invocation_state != "succeeded" or result.response is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance document embedding is unavailable"
                )
            return result.response

        context = _seal_relevance_host_projection_worker_context(
            operation_binding_context=binding,
            projection_storage=database,
            vector_space=vector_space,
            embed_documents=None if recovery else embed_documents,
        )

        def invoke_current_worker() -> Any:
            require_current()
            return prepared.worker.invoke(request, context)

        scope = self._mounted_runtime.open_operation_scope()
        try:
            raw = scope._run_while_active(invoke_current_worker)
            database.require_outside_transaction()  # A caught uncertain outcome cannot release a receipt.
            if retirement:
                result = validate_retirement_receipt(raw, request=request, record=record)
                require_current()
                return result
            result = (
                validate_relevance_host_projection_worker_recovery(
                    raw,
                    request=request,
                    record=record,
                    operation=operation,
                )
                if recovery
                else validate_relevance_host_projection_worker_receipt(
                    raw,
                    record=record,
                    operation=operation,
                )
            )
            # Source writes do not invalidate an exact completed operation.
            # Keep authority/route fences, then let settlement coalesce its
            # newer watermark without misclassifying the known receipt.
            self._require_operation_current(
                record=record,
                prepared=prepared,
                operation=operation,
                require_exact_target=False,
                retirement=retirement,
            )
            return result
        finally:
            context._revoke()
            scope.revoke()

    def _require_operation_current(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        require_exact_target: bool,
        retirement: bool = False,
    ) -> None:
        self._require_operation_authority_current(
            record=record,
            prepared=prepared,
            operation=operation,
            retirement=retirement,
        )
        if type(prepared) is PreparedRelevanceHostProjectionRecovery:
            if retirement:
                self._planner.revalidate_recovery(record=record, prepared=prepared, retirement=True)
            else:
                self._planner.revalidate_recovery(record=record, prepared=prepared)
            return

        def require_authorized(authority_scope) -> None:
            with projection_storage_snapshot(storage=self._storage) as storage:
                require_relevance_host_projection_maintenance_authorization(
                    authority_scope=authority_scope, storage=storage
                )

        current = self._planner.revalidate_prepared(
            record=record,
            prepared=prepared,
            require_maintenance_authorization=require_authorized,
        )
        current_revision = current.source_coordinate.corpus_revision
        target_revision = operation.target_corpus_revision
        if require_exact_target and current_revision > target_revision:
            # An assistant reply can be published after a user-message batch
            # was sealed. Prove that only immutable messages were appended;
            # retain the exact batch/operation and coalesce after its receipt.
            # Eligibility changes, change-back and other sources still fail.
            with projection_storage_snapshot(storage=self._storage) as storage:
                growth = (
                    storage.source.messages.growth_preserves_messages(
                        after_revision=target_revision, minimum_revision=current_revision
                    )
                    if is_message_source(current.source)
                    else False
                )
                if growth:
                    return
        if current_revision < target_revision or (
            require_exact_target and current_revision != target_revision
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance source target is no longer exact"
            )

    def _require_operation_authority_current(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        retirement: bool = False,
        selected=None,
    ) -> None:
        """Fence one selected-database effect without reconstructing the full plan."""

        with (
            projection_storage_snapshot(storage=self._storage)
            if selected is None
            else nullcontext(selected)
        ) as storage:
            store = storage.projections
            durable = store.get(record.job_id)
            frozen = store.get_outcome_unknown_for_source(
                source_authority_id=record.authorization.payload["source_authority_id"],
                source_corpus_id=record.authorization.payload["source_corpus_id"],
                source_plugin_id=record.authorization.payload["source_plugin_id"],
            )
            job = storage.runtime.get_job(record.job_id)
            abandoned = store.read_abandonment(record) if retirement else None
            if not retirement and type(prepared) is not PreparedRelevanceHostProjectionRecovery:
                require_relevance_host_projection_maintenance_authorization(
                    authority_scope=prepared.maintenance_authority_scope,
                    storage=storage,
                )
        if retirement:
            if (
                type(prepared) is not PreparedRelevanceHostProjectionRecovery
                or record.lifecycle_state
                is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
                or durable != record
                or frozen != record
                or abandoned is not None
                or job is None
                or job.state is not JobState.RUNNING
                or record.inflight_operation != operation
            ):
                raise RelevanceHostProjectionRouteDrifted("index retirement target changed")
            return
        if (
            durable is None
            or frozen is not None
            or job is None
            or job.state is not JobState.RUNNING
            or durable.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
            or durable.authorization_digest != record.authorization_digest
            or durable.acquisition_generation != record.acquisition_generation
            or durable.checkpoint.revision != record.checkpoint.revision
            or durable.checkpoint.target_revision != record.checkpoint.target_revision
            or durable.inflight_operation != operation
        ):
            raise RelevanceHostProjectionRouteDrifted(
                "relevance projection durable operation is no longer current"
            )
        if type(prepared) is PreparedRelevanceHostProjectionRecovery:
            return


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionWorkerRequest:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        try:
            frozen = freeze_json_like(dict(self.payload))
            if (
                frozen["schema_id"] != RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID
                or frozen["schema_version"] != 1
                or frozen["phase"] not in {"execute", "recover_receipt", "abandon_generation"}
                or frozen["operation_kind"] not in {"seed", "apply", "finalize"}
            ):
                raise ValueError
            if frozen.get("base_generation_handoff") is not None:
                base = RelevanceHostProjectionBaseGeneration.from_payload(frozen["base_generation"])
                if base.digest != frozen["base_generation_digest"]:
                    raise ValueError
                _validated_base_generation_handoff(
                    frozen["base_generation_handoff"],
                    base_generation=base,
                    operation_kind=frozen["operation_kind"],
                )
            elif "base_generation_handoff" in frozen:
                frozen = freeze_json_like(
                    {
                        key: value
                        for key, value in frozen.items()
                        if key != "base_generation_handoff"
                    }
                )
        except Exception:
            raise ValueError("relevance projection worker request is invalid") from None
        object.__setattr__(self, "payload", frozen)

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class ValidatedRelevanceHostProjectionReceipt:
    payload: Mapping[str, Any] = field(repr=False)
    indexed_through_revision: int
    provider_coverage: RelevanceHostProjectionCoverageState
    readiness: str

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class ValidatedRelevanceHostProjectionRecoveryOutcome:
    """Provider-durable terminal recovery outcome for one exact operation."""

    payload: Mapping[str, Any] = field(repr=False)

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]


def build_relevance_host_projection_worker_request(
    *,
    record: RelevanceHostProjectionCoordinationRecord,
    prepared: PreparedRelevanceHostProjectionOperation,
    operation: RelevanceHostProjectionOperation,
    phase: str,
    batch: RelevanceHostProjectionBatch | None,
    storage,
) -> RelevanceHostProjectionWorkerRequest:
    payload: dict[str, Any] = {
        "schema_id": RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": operation.operation_id,
        "operation_digest": operation.digest,
        "phase": phase,
        "operation_kind": operation.operation_kind.value,
        "operation_route_digest": record.operation_route_digest,
        "maintenance_route_digest": record.maintenance_route_digest,
        "maintenance_authority_scope_digest": record.authorization.payload[
            "maintenance_authority_scope_digest"
        ],
        "source_authority_id": record.authorization.payload["source_authority_id"],
        "authority_binding_digest": prepared.source_coordinate.authority_binding_digest,
        "privacy_scope_digest": record.authorization.payload["privacy_scope_digest"],
        "tenant_scope_digest": record.authorization.payload["tenant_scope_digest"],
        "target_authority_id": prepared.target_authority_id,
        "source_plugin_id": record.authorization.payload["source_plugin_id"],
        "corpus_id": record.authorization.payload["source_corpus_id"],
        "provider_runtime_artifact_digest": record.authorization.payload[
            "provider_runtime_artifact_digest"
        ],
        "canonical_corpus_revision": operation.target_corpus_revision,
        "target_generation": dict(record.authorization.target_generation.payload),
        "target_generation_digest": record.target_generation_digest,
        "base_generation": (
            None if record.base_generation is None else dict(record.base_generation.payload)
        ),
        "base_generation_digest": (
            None if record.base_generation is None else record.base_generation.digest
        ),
        "ranking_descriptor": dict(record.ranking_descriptor.payload),
    }
    if operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
        payload["batch_digest"] = operation.batch_digest
        payload["indexed_through_revision"] = operation.through_revision
        if phase == "execute":
            if batch is None or batch.batch_digest != operation.batch_digest:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "sealed relevance projection batch is unavailable"
                )
            payload["items"] = [dict(item) for item in batch.items]
            payload["tombstones"] = [dict(item) for item in batch.tombstones]
    fields = _REQUEST_COMMON_FIELDS
    handoff = _base_generation_handoff(
        record=record,
        prepared=prepared,
        operation=operation,
        phase=phase,
        storage=storage,
    )
    if handoff is not None:
        payload["base_generation_handoff"] = handoff
        fields |= frozenset({"base_generation_handoff"})
    if operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
        fields |= frozenset({"batch_digest", "indexed_through_revision"})
        if phase == "execute":
            fields |= frozenset({"items", "tombstones"})
    if (
        phase not in {"execute", "recover_receipt", "abandon_generation"}
        or frozenset(payload) != fields
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance projection worker request is unavailable"
        )
    return RelevanceHostProjectionWorkerRequest(payload)


def _base_generation_handoff(*, record, prepared, operation, phase, storage):
    """Reconstruct prior custody; the historical grant supplies facts, never authority."""
    base = record.base_generation
    if (
        operation.operation_kind is not RelevanceHostProjectionOperationKind.SEED
        or base is None
        or base.maintenance_route_digest == record.maintenance_route_digest
    ):
        return None
    with projection_storage_snapshot(storage=storage) as session:
        store = session.projections
        previous = store.get(base.job_id)
        job = session.runtime.get_job(base.job_id)
        if (
            previous is None
            or previous.as_promoted_base_generation() != base
            or store.get_promoted_for_route(base.maintenance_route_digest) != previous
            or job is None
            or job.job_type != RELEVANCE_HOST_PROJECTION_JOB_TYPE
            or RelevanceHostProjectionJobAuthorization.from_metadata(
                job_id=job.id, metadata=RelevanceHostProjectionJobMetadata.from_payload(job.payload)
            )
            != previous.authorization
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation custody changed")
        digest = previous.authorization.payload["maintenance_authority_scope_digest"]
        grant = relevance_host_projection_maintenance_grant(authority_scope_digest=digest)
        retained, _revision = session.grants.get_current_with_event_revision(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope_digest=digest,
        )
        if retained is None:
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation scope unavailable")
        scope = RelevanceHostProjectionMaintenanceAuthorityScope.from_payload(
            retained.authority_scope
        )
        if (
            scope.digest != digest
            or scope.payload != retained.authority_scope
            or scope.facet_set != previous.facet_set
            or scope.embedding_vector_space_digest
            != previous.ranking_descriptor.vector_space_digest
            or any(
                getattr(scope, name) != previous.authorization.payload[name]
                for name in (
                    "operation_route_digest",
                    "source_authority_id",
                    "source_corpus_id",
                    "privacy_scope_digest",
                    "tenant_scope_digest",
                    "source_plugin_id",
                    "provider_id",
                    "provider_plugin_id",
                    "provider_runtime_artifact_digest",
                    "embedding_target_digest",
                    "embedding_binding_digest",
                )
            )
            or scope.embedding_vector_space_digest != record.ranking_descriptor.vector_space_digest
            or any(
                getattr(scope, name) != record.authorization.payload[name]
                for name in (
                    "source_authority_id",
                    "source_corpus_id",
                    "source_plugin_id",
                    "provider_id",
                    "provider_plugin_id",
                )
            )
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable("base-generation scope changed")
        if phase == "execute":
            plan = prepared.provider_plan
            proof = plan.promoted_source_compatibility
            if (
                plan.compatible_promoted_generation != base
                or proof is None
                or proof.previous_scope != scope
                or not proof.matches(
                    sealed_route=prepared.sealed_route,
                    source_coordinate=prepared.source_coordinate,
                    promoted_record=previous,
                )
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "base-generation source proof changed"
                )
        return _validated_base_generation_handoff(
            {
                "base_generation_digest": base.digest,
                **{
                    name: getattr(scope, name)
                    for name in (
                        "authority_binding_digest",
                        "privacy_scope_digest",
                        "tenant_scope_digest",
                        "provider_runtime_artifact_digest",
                    )
                },
            },
            base_generation=base,
            operation_kind="seed",
        )


def validate_retirement_receipt(value, *, request, record):
    """Retirement acknowledges uncertainty; it never claims the model had no effect."""
    expected = {
        "schema_id": "branespace.relevance_projection.host_local.retirement_receipt.v1",
        "schema_version": 1,
        "request_digest": request.digest,
        "operation_digest": record.inflight_operation.digest,
        "target_generation_digest": record.target_generation_digest,
        "outcome": "abandoned",
        "previous_effect_outcome": "outcome_unknown",
    }
    if not isinstance(value, Mapping) or dict(value) != expected:
        raise RelevanceHostProjectionWorkerProofInvalid("index retirement receipt is invalid")
    return ValidatedRelevanceHostProjectionRecoveryOutcome(freeze_json_like(expected))


def core_effect_unresolved_digest(
    *,
    record: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
    reason: str = "provider_recovery_authority_unavailable",
) -> str:
    """Seal Core evidence when the exact provider recovery route has drifted."""

    if record.inflight_operation != operation or reason not in _CORE_EFFECT_UNRESOLVED_REASONS:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "unresolved relevance projection operation is unavailable"
        )
    return _canonical_digest(
        {
            "schema_id": _CORE_EFFECT_UNRESOLVED_SCHEMA_ID,
            "schema_version": 1,
            "outcome": "outcome_unknown",
            "reason": reason,
            "authorization_digest": record.authorization_digest,
            "operation_digest": operation.digest,
            "operation_route_digest": record.operation_route_digest,
            "maintenance_route_digest": record.maintenance_route_digest,
            "target_generation_digest": record.target_generation_digest,
            "ranking_descriptor_digest": record.ranking_descriptor.digest,
        }
    )


def validate_relevance_host_projection_worker_receipt(
    value: Any,
    *,
    record: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
) -> ValidatedRelevanceHostProjectionReceipt:
    try:
        if not isinstance(value, Mapping):
            raise ValueError
        payload = dict(value)
        if (
            frozenset(payload) != _RECEIPT_FIELDS
            or payload["schema_id"] != RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["operation_id"] != operation.operation_id
            or payload["operation_kind"] != operation.operation_kind.value
            or payload["batch_digest"] != operation.batch_digest
            or payload["target_generation"] != record.authorization.target_generation.payload
            or payload["target_generation_digest"] != record.target_generation_digest
            or payload["canonical_corpus_revision"] != operation.target_corpus_revision
            or payload["ranking_descriptor"] != record.ranking_descriptor.payload
            or type(payload["indexed_through_revision"]) is not int
            or payload["indexed_through_revision"] < 0
            or payload["indexed_through_revision"] > operation.target_corpus_revision
        ):
            raise ValueError
        coverage = RelevanceHostProjectionCoverageState(payload["coverage"])
        readiness = payload["readiness"]
        if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
            if (
                record.base_generation is None
                or payload["indexed_through_revision"]
                != record.base_generation.indexed_through_revision
                or readiness != "indexing"
                or coverage
                not in {
                    RelevanceHostProjectionCoverageState.LAGGING,
                    RelevanceHostProjectionCoverageState.COMPLETE,
                }
            ):
                raise ValueError
        elif operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
            if (
                payload["indexed_through_revision"] != operation.through_revision
                or readiness != "indexing"
                or coverage
                not in {
                    RelevanceHostProjectionCoverageState.LAGGING,
                    RelevanceHostProjectionCoverageState.COMPLETE,
                }
            ):
                raise ValueError
        elif payload["indexed_through_revision"] != operation.through_revision or (
            readiness,
            coverage.value,
        ) not in {("ready", "complete"), ("unavailable", "partial")}:
            raise ValueError
        expected_provider_coverage = (
            RelevanceHostProjectionCoverageState.COMPLETE
            if payload["indexed_through_revision"] == operation.target_corpus_revision
            else RelevanceHostProjectionCoverageState.LAGGING
        )
        if (
            operation.operation_kind is not RelevanceHostProjectionOperationKind.FINALIZE
            and coverage is not expected_provider_coverage
        ):
            raise ValueError
        frozen = freeze_json_like(payload)
        return ValidatedRelevanceHostProjectionReceipt(
            payload=frozen,
            indexed_through_revision=payload["indexed_through_revision"],
            provider_coverage=coverage,
            readiness=readiness,
        )
    except Exception:
        raise RelevanceHostProjectionWorkerProofInvalid(
            "relevance projection provider receipt is invalid"
        ) from None


def validate_relevance_host_projection_worker_recovery(
    value: Any,
    *,
    request: RelevanceHostProjectionWorkerRequest,
    record: RelevanceHostProjectionCoordinationRecord,
    operation: RelevanceHostProjectionOperation,
) -> ValidatedRelevanceHostProjectionReceipt | ValidatedRelevanceHostProjectionRecoveryOutcome:
    """Validate either the exact committed receipt or durable terminal abort proof."""

    try:
        if request.payload["phase"] != "recover_receipt" or not isinstance(value, Mapping):
            raise ValueError
        if value.get("schema_id") == RELEVANCE_HOST_PROJECTION_PROVIDER_RECEIPT_SCHEMA_ID:
            return validate_relevance_host_projection_worker_receipt(
                value,
                record=record,
                operation=operation,
            )
        payload = dict(value)
        if (
            frozenset(payload) != _RECOVERY_OUTCOME_FIELDS
            or payload["schema_id"] != RELEVANCE_HOST_PROJECTION_PROVIDER_RECOVERY_OUTCOME_SCHEMA_ID
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or (payload["outcome"], payload["operation_state"])
            not in {
                ("not_committed", "aborted"),
                ("outcome_unknown", "effect_unresolved"),
            }
            or payload["recovery_request_digest"] != request.digest
            or payload["operation_digest"] != operation.digest
            or payload["operation_route_digest"] != record.operation_route_digest
            or payload["maintenance_route_digest"] != record.maintenance_route_digest
            or payload["target_generation_digest"] != record.target_generation_digest
            or payload["ranking_descriptor_digest"] != record.ranking_descriptor.digest
        ):
            raise ValueError
        return ValidatedRelevanceHostProjectionRecoveryOutcome(
            payload=freeze_json_like(payload),
        )
    except RelevanceHostProjectionMaintenanceUnavailable:
        raise
    except Exception:
        raise RelevanceHostProjectionWorkerProofInvalid(
            "relevance projection provider recovery outcome is invalid"
        ) from None


__all__ = (
    "RelevanceHostProjectionWorkerInvoker",
    "RelevanceHostProjectionWorkerRequest",
    "RelevanceHostProjectionWorkerProofInvalid",
    "ValidatedRelevanceHostProjectionReceipt",
    "ValidatedRelevanceHostProjectionRecoveryOutcome",
    "build_relevance_host_projection_worker_request",
    "core_effect_unresolved_digest",
    "validate_relevance_host_projection_worker_receipt",
    "validate_relevance_host_projection_worker_recovery",
)
