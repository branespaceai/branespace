"""Closed host/provider protocol for one relevance projection operation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
)
from branespace.app.services.models.embedding.bound_storage import _EmbeddingParentRead
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionBaseGeneration,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionOperation,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RelevanceHostProjectionMaintenanceAuthorityScope,
    relevance_host_projection_maintenance_grant,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    projection_request_digest,
)

from ..persistence.current_operation import (
    current_operation_request,
    require_operation_authority_current,
)
from ..persistence.projections import projection_storage_snapshot
from ..persistence.provider_state import SelectedProjectionStateController
from ..persistence.vector_sources import (
    capture_vector_sources,
    capture_vector_tombstones,
    require_material_sources_current,
)
from ..runtime.worker_context import (
    RelevanceHostProjectionWorkerOperationBindingContext,
    _seal_relevance_host_projection_worker_context,
    _validated_base_generation_handoff,
)
from ..sources.canonical import is_message_source
from .authorization import observe_maintenance_authorization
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

        def require_current() -> None:
            self._require_operation_current(
                record=record,
                prepared=prepared,
                operation=operation,
                require_exact_target=require_exact_target,
                retirement=retirement,
                require_material_authority=require_material_authority,
            )

        def require_material_authority(selected=None) -> None:
            # A retained batch is no authority to disclose a now-unowned resource.
            # Recovery-only requests carry no items and gain no content access.
            with (
                projection_storage_snapshot(storage=self._storage)
                if selected is None
                else nullcontext(selected)
            ) as storage:
                require_material_sources_current(
                    source=prepared.source,
                    items=request.payload.get("items", ()),
                    tombstones=request.payload.get("tombstones", ()),
                    storage=storage,
                )

        def require_database_effect_current(selected=None):
            # The full source/provider/ranking plan is fenced before provider
            # dispatch, around every embedding egress, and before receipt
            # release. Selected-database provider effects need the cheaper exact
            # durable-operation and maintenance-grant fence so transaction
            # count cannot multiply catalog/model-plan reconstruction cost.
            return self._require_operation_authority_current(
                record=record,
                prepared=prepared,
                operation=operation,
                retirement=retirement,
                selected=selected,
            )

        def require_embedding_current() -> None:
            with self._storage.read_operation(
                self._current_operation_request(record, prepared, retirement=retirement)
            ) as selected:
                require_database_effect_current(selected)
                require_material_authority(selected)

        @contextmanager
        def embedding_parent_inputs():
            # The child and its parent consume one fresh operation observation;
            # no stored permission or earlier source-ownership verdict is reused.
            with self._storage.read_operation(
                self._current_operation_request(record, prepared, retirement=retirement)
            ) as selected:

                def require_parent():
                    require_database_effect_current(selected)
                    require_material_authority(selected)

                yield selected.source.session, embedding_revalidation(require_parent)

        vector_space = (
            None
            if recovery
            else prepared.provider_plan.document_embedding_child.binding.vector_space
        )

        def observe_selected_current(session, current_operation=None):
            selected = self._storage.bind_session(session, current_operation=current_operation)
            durable = require_database_effect_current(selected)
            require_material_authority(selected)
            return durable

        database = context = None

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
                pre_provider_revalidation=_EmbeddingParentRead(embedding_parent_inputs),
                before_provider_dispatch=prepare_dispatch,
            )
            if result.invocation_state != "succeeded" or result.response is None:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance document embedding is unavailable"
                )
            return result.response

        def invoke_current_worker() -> Any:
            nonlocal database, context
            inputs = []

            def capture_inputs(selected=None):
                with (
                    projection_storage_snapshot(storage=self._storage)
                    if selected is None
                    else nullcontext(selected)
                ) as storage:
                    require_material_authority(storage)
                    handoff = _base_generation_handoff(
                        record=record,
                        prepared=prepared,
                        operation=operation,
                        phase=request.payload["phase"],
                        storage=self._storage,
                        selected=storage,
                    )
                    if request.payload.get("base_generation_handoff") != handoff:
                        raise RelevanceHostProjectionMaintenanceUnavailable(
                            "base-generation handoff changed"
                        )
                    vectors, records = capture_vector_sources(
                        source=prepared.source,
                        activated_records=() if recovery else prepared.activated_records,
                        target_authority_id=prepared.target_authority_id,
                        items=request.payload.get("items", ()),
                        storage=storage,
                    )
                    tombstones = capture_vector_tombstones(
                        source=prepared.source,
                        activated_records=() if recovery else prepared.activated_records,
                        target_authority_id=prepared.target_authority_id,
                        tombstones=request.payload.get("tombstones", ()),
                    )
                    inputs.append((handoff, vectors, records, tombstones))

            # Acquire the plan, grants, Job, source ownership and exact allowed
            # vectors together. The remaining constructors are pure host code;
            # the next boundary is the worker dispatch itself.
            self._require_operation_current(
                record=record,
                prepared=prepared,
                operation=operation,
                require_exact_target=require_exact_target,
                retirement=retirement,
                require_material_authority=capture_inputs,
            )
            if not inputs:
                raise RelevanceHostProjectionMaintenanceUnavailable("worker inputs unavailable")
            handoff, allowed_vectors, allowed_records, tombstones = inputs[-1]
            database = SelectedProjectionStateController(
                provider=self._storage.provider,
                history=self._storage.history,
                record=record,
                request_digest=request.digest,
                phase=request.payload["phase"],
                retirement_lookup=retirement_lookup,
                observe_current=observe_selected_current,
                current_request=self._current_operation_request(
                    record,
                    prepared,
                    retirement=retirement,
                ),
                vector_space=vector_space,
                allowed_vectors=allowed_vectors,
                allowed_records=allowed_records,
                tombstones=tombstones,
            )
            binding = RelevanceHostProjectionWorkerOperationBindingContext.from_operation(
                record=record,
                operation=operation,
                authority_binding_digest=prepared.source_coordinate.authority_binding_digest,
                target_authority_id=prepared.target_authority_id,
                worker_facet_id=prepared.worker.worker_facet_id,
                base_generation_handoff=handoff,
            )

            context = _seal_relevance_host_projection_worker_context(
                operation_binding_context=binding,
                projection_storage=database,
                vector_space=vector_space,
                embed_documents=None if recovery else embed_documents,
            )

            return prepared.worker.invoke(request, context)

        scope = self._mounted_runtime.open_operation_scope()
        try:
            raw = scope._run_while_active(invoke_current_worker)
            database.require_outside_transaction()  # A caught uncertain outcome cannot release a receipt.
            if retirement:
                result = validate_retirement_receipt(raw, request=request, record=record)
                retained = database.with_snapshot(lambda state: state.retirement())
                if retained is None or retained.request_digest != request.digest:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "exact selected-storage retirement receipt is unavailable"
                    )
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
            if context is not None:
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
        require_material_authority=None,
    ) -> None:
        if type(prepared) is PreparedRelevanceHostProjectionRecovery:
            self._require_operation_authority_current(
                record=record, prepared=prepared, operation=operation, retirement=retirement
            )
            if retirement:
                self._planner.revalidate_recovery(record=record, prepared=prepared, retirement=True)
            else:
                self._planner.revalidate_recovery(record=record, prepared=prepared)
            if require_material_authority is not None:
                require_material_authority()
            return

        current_request = self._current_operation_request(record, prepared, retirement=retirement)
        checked = False

        def require_current_facts(storage, authorization):
            nonlocal checked
            if authorization.maintenance_authority_scope != prepared.maintenance_authority_scope:
                raise RelevanceHostProjectionRouteDrifted("relevance maintenance scope changed")
            self._require_operation_authority_current(
                record=record, prepared=prepared, operation=operation, selected=storage
            )
            current_revision = authorization.source_coordinate.corpus_revision
            target_revision = operation.target_corpus_revision
            # Immutable appended messages may be coalesced after the exact
            # sealed operation. Eligibility changes and change-back still fail.
            growth = (
                require_exact_target
                and current_revision > target_revision
                and is_message_source(authorization.source)
                and storage.source.messages.growth_preserves_messages(
                    after_revision=target_revision, minimum_revision=current_revision
                )
            )
            if current_revision < target_revision or (
                require_exact_target and current_revision != target_revision and not growth
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance source target is no longer exact"
                )
            if require_material_authority is not None:
                require_material_authority(storage)
            checked = True

        def require_authorized(authority_scope, *, storage=None):
            with (
                self._storage.read_operation(current_request)
                if storage is None
                else nullcontext(storage)
            ) as storage:
                return observe_maintenance_authorization(
                    authority_scope=authority_scope, storage=storage
                )

        self._planner.revalidate_prepared(
            record=record,
            prepared=prepared,
            require_maintenance_authorization=require_authorized,
            require_current_facts=require_current_facts,
            current_request=current_request,
        )
        if not checked:
            raise RelevanceHostProjectionMaintenanceUnavailable("current operation was not checked")

    def _require_operation_authority_current(
        self,
        *,
        record: RelevanceHostProjectionCoordinationRecord,
        prepared: PreparedRelevanceHostProjectionOperation,
        operation: RelevanceHostProjectionOperation,
        retirement: bool = False,
        selected=None,
    ) -> RelevanceHostProjectionCoordinationRecord:
        """Fence one selected-database effect without reconstructing the full plan."""

        return require_operation_authority_current(
            storage_owner=self._storage,
            request=self._current_operation_request(record, prepared, retirement=retirement),
            record=record, prepared=prepared, operation=operation,
            retirement=retirement, selected=selected,
        )

    @staticmethod
    def _current_operation_request(record, prepared, *, retirement=False):
        return current_operation_request(
            record,
            recovery=type(prepared) is PreparedRelevanceHostProjectionRecovery,
            retirement=retirement,
        )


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
        return projection_request_digest(self.payload)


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


def _base_generation_handoff(*, record, prepared, operation, phase, storage, selected=None):
    """Reconstruct prior custody; the historical grant supplies facts, never authority."""
    base = record.base_generation
    if (
        operation.operation_kind is not RelevanceHostProjectionOperationKind.SEED
        or base is None
        or base.maintenance_route_digest == record.maintenance_route_digest
    ):
        return None
    with (
        projection_storage_snapshot(storage=storage) if selected is None else nullcontext(selected)
    ) as session:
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
