"""Explicit retirement of one frozen index; its original outcome stays unknown."""

from contextlib import nullcontext

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)

from .contracts import RelevanceHostProjectionMaintenanceUnavailable
from .operator import changed_embedding_target
from .worker_protocol import build_relevance_host_projection_worker_request


def retirement_proof(owner, record):
    with owner._read_storage() as storage:
        return storage.projections.read_abandonment(record)


def prepare_retirement(owner, record):
    if record.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN or record.inflight_operation is None:
        raise ValueError("only an unfinished, frozen index can be retired")
    prepared = owner._planner.prepare_recovery_for_record(record, retirement=True)
    owner._worker_invoker._require_operation_current(
        record=record,
        prepared=prepared,
        operation=record.inflight_operation,
        require_exact_target=False,
        retirement=True,
    )
    return prepared


def abandon_frozen_index(
    owner,
    record,
    *,
    failure,
    lookup_only=False,
    automatic_recovery_claim_id=None,
    require_automatic_current=None,
):
    """Confirm selected-database retirement before releasing the source for a fresh Job.

    Lost responses use the identical request with a read-only selected-store view.
    Without an existing receipt, that lookup cannot retire anything or call a model.
    """
    automatic = automatic_recovery_claim_id is not None
    if automatic != callable(require_automatic_current):
        raise ValueError("automatic retirement authority is unavailable")
    previous = retirement_proof(owner, record)
    if previous is not None:
        return previous
    prepared = prepare_retirement(owner, record)
    operation = record.inflight_operation
    request = build_relevance_host_projection_worker_request(
        record=record,
        prepared=prepared,
        operation=operation,
        phase="abandon_generation",
        batch=None,
        storage=owner._storage,
    )
    receipt = owner._worker_invoker.invoke(
        record=record,
        prepared=prepared,
        operation=operation,
        request=request,
        require_exact_target=False,
        retirement_lookup=lookup_only,
        **({"_retirement_authority": require_automatic_current} if automatic else {}),
    )
    # Revalidate the currently activated retirement implementation before recording
    # its receipt. Canonical retirement and the terminal Job transition are atomic.
    owner._planner.revalidate_recovery(record=record, prepared=prepared, retirement=True)
    with owner._storage.open() as storage, storage.transaction() as scope:
        if automatic:
            require_automatic_current(storage)
        previous = storage.projections.read_abandonment(record)
        if previous is not None:
            return previous
        event = storage.projections.append_abandonment(
            scope=scope,
            record=record,
            failure_id=failure.failure_id,
            failure_revision=failure.revision,
            request_digest=request.digest,
            provider_receipt_digest=receipt.digest,
            provider_runtime_artifact_digest=(
                prepared.sealed_route.provider.provider_runtime_artifact_digest
            ),
            **({"automatic_recovery_claim_id": automatic_recovery_claim_id} if automatic else {}),
        )
        storage.jobs.transition_job_in_current_transaction(
            scope=scope,
            job_id=record.job_id,
            state=JobState.FAILED,
            actor_id=(
                "kernel.relevance.projection_maintenance.automatic"
                if automatic
                else "kernel.operational.operator"
            ),
        )
        if automatic:
            from contextlib import suppress

            from branespace.app.services.operational_failures.relevance import _abandonment_evidence
            from branespace.kernel.domain.substrate.operational_failures import (
                OperationalFailureConflict,
            )

            reporting, _, _ = storage.operational_failure_services()
            with suppress(OperationalFailureConflict):
                reporting.resolve_failure(
                    failure_id=failure.failure_id,
                    expected_revision=failure.revision,
                    evidence=_abandonment_evidence(event),
                    scope=scope,
                )
    # The normal maintenance worker discovers the successor, using current grants
    # and new operation identities. No model authority is conferred by retirement.
    return event


def recover_scheduled_frozen_index(owner) -> bool:
    """Consume only hints discovered by normal reconciliation; never poll independently.

    The hints contain Job identities, never retained authority. Every attempt reads
    its exact current record and independently proves the automatic recovery policy.
    """
    while getattr(owner, "_automatic_recovery_jobs", ()):
        job_id, *remaining = owner._automatic_recovery_jobs
        owner._automatic_recovery_jobs = tuple(remaining)
        record = None
        try:
            record = owner.read_recovery_record(job_id)
            planning = owner._provider_planning_scope
            with nullcontext() if planning is None else planning():
                if _recover(owner, record):
                    return True
        except Exception as error:
            # Keep the exact frozen evidence and its existing actionable incident.
            # A consumed allowance only permits receipt lookup on another wake.
            from .diagnostics import report_maintenance_failure

            report_maintenance_failure(record, error, stage="automatic_retirement")
    return False


def _recover(owner, record):
    if (
        record.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN
        or record.inflight_operation is None
        or owner._planner._inspection_configuration is None
    ):
        return False
    with owner._read_storage() as storage:
        if not storage.projections.automatic_recovery_available(record):
            return False
    guard = _AutomaticRetirementAuthority(owner, record)
    guard.warm()
    # Claim and current authority share the canonical writer. A lost response or
    # restart never authorizes a second retirement entry for this reservation.
    with owner._storage.open() as storage, storage.transaction() as scope:
        failure = guard(storage)
        claim, entered = storage.projections.claim_automatic_recovery(scope=scope, record=record)
    if claim is None:
        return False
    event = abandon_frozen_index(
        owner,
        record,
        failure=failure,
        lookup_only=not entered,
        automatic_recovery_claim_id=claim.id,
        require_automatic_current=guard,
    )
    # Logical retirement alone releases quarantine. Native derived artifacts use
    # the same separately fenced cleanup already used by operator retirement.
    from branespace.app.services.operational_failures.native_cleanup import (
        cleanup_after_abandonment,
    )

    cleanup_after_abandonment(owner, record, event)
    return True


class _AutomaticRetirementAuthority:
    """Fresh, callback-free writer and provider-entry checks for local recovery."""

    def __init__(self, owner, record):
        self.owner, self.record = owner, record

    def _source(self, sources, records):
        plugin_id = self.record.authorization.payload["source_plugin_id"]
        source = next((item for item in sources if item.source_plugin_id == plugin_id), None)
        if source is None:
            raise RelevanceHostProjectionMaintenanceUnavailable("index source changed")
        return source, records.get(plugin_id, ())

    def warm(self):
        # A cold provider metadata recipe may be prepared only outside a writer.
        # It supplies no authority: every later gate uses fresh retained-only facts.
        planner = self.owner._planner
        source, records = self._source(*planner.source_catalogs())
        current = planner.prepare_authorization_route(
            source=source, records=records, generation=None
        )
        self._require_local_target(current)

    def _require_local_target(self, current):
        if current is None:
            raise RelevanceHostProjectionMaintenanceUnavailable("index recovery plan unavailable")
        binding = current.embedding_preplan.document_embedding_child.binding
        old = self.record.authorization.payload
        coordinate = current.source_coordinate
        if (
            binding.data_egress_class not in {"none", "local_process"}
            or changed_embedding_target(self.record, current)
            or old["source_authority_id"] != coordinate.source_authority_id
            or old["source_corpus_id"] != coordinate.source_corpus_id
            or old["privacy_scope_digest"] != coordinate.privacy_scope_digest
            or old["tenant_scope_digest"] != coordinate.tenant_scope_digest
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "automatic index recovery requires the same local authorized target"
            )

    def __call__(self, storage=None):
        from branespace.app.services.operational_failures.relevance import capture_active_failure

        owner, planner = self.owner, self.owner._planner
        with (
            owner._read_storage() if storage is None else nullcontext(storage) as selected,
            planner._inspection_configuration(selected) as configuration,
        ):
            source, records = self._source(
                *planner.source_catalogs(
                    storage=selected,
                    configuration_reader=configuration.read_configuration,
                )
            )
            inputs = planner._authorization_inputs(
                source=source,
                records=records,
                generation=None,
                storage=selected,
            )
            current = planner._authorization_from_inputs(
                source=source,
                records=records,
                inputs=inputs,
                configuration=configuration,
            )
            self._require_local_target(current)
            owner._require_authorization(current.maintenance_authority_scope, storage=selected)
            failure = capture_active_failure(owner, self.record, storage=selected)
            if (
                failure is None
                or failure.last_request is not None
                and failure.last_request.status in {"pending", "outcome_unknown"}
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "index recovery incident is unavailable or already being recovered"
                )
            return failure
