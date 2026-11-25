"""Content-free maintenance observations and exact existing-owner recovery."""

import hashlib
from contextlib import suppress

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as AttemptState,
)
from branespace.app.services.relevance.maintenance.runtime import (
    RelevanceExactRecoveryTarget,
    promotion_metadata_is_current,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as OperationKind,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.operational_failures import (
    OBSERVED,
    FailureEvidence,
    FailureObservation,
    RecoveryAction,
)

OPERATION = "relevance.projection.host_local.v1"
MAX_RECOVERY_TRANSITIONS = 32
_FAILURE_REASONS = frozenset(
    {
        "relevance.maintenance.retry",
        "relevance.maintenance.permission_registry_unavailable",
        "relevance.maintenance.provider_outcome_unresolved",
        "relevance.maintenance.receipt_recovery_unavailable",
        "relevance.maintenance.provider_receipt_settlement_retry",
        "relevance.maintenance.provider_finalization_unavailable",
        "relevance.maintenance.provider_operation_not_committed",
        "relevance.maintenance.embedding_effect_outcome_unknown",
        "relevance.maintenance.native_layout_outcome_unknown",
        "relevance.maintenance.native_layout_precondition_unavailable",
        "relevance.maintenance.route_drifted_after_receipt",
    }
)


def _canonical_digest(payload):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def problem_key(record):
    """Stable exact availability scope; mutable generation/release are action fences."""
    payload = record.authorization.payload
    scope = {
        name: payload[name]
        for name in (
            "source_authority_id",
            "source_corpus_id",
            "source_plugin_id",
            "provider_id",
            "provider_plugin_id",
            "privacy_scope_digest",
            "tenant_scope_digest",
            "facet_set",
        )
    }
    return "indexing:" + _canonical_digest(scope)


def evidence_for_record(record):
    digest = _canonical_digest(
        {
            "authorization": record.authorization_digest,
            "lifecycle": record.lifecycle_state.value,
            "acquisition_generation": record.acquisition_generation,
            "checkpoint": record.checkpoint.digest,
            "operation": None
            if record.inflight_operation is None
            else record.inflight_operation.digest,
            "terminal_outcome": record.terminal_provider_outcome_digest,
        }
    )
    return (FailureEvidence(RelationTargetType.JOB, record.job_id, digest),)


def _record_observation(owner, observation):
    from .commands import mark_reporting_unavailable

    try:
        with owner.recovery_transaction() as (_, service, scope):
            return service.observe_failure(observation, scope=scope)
    except Exception:
        mark_reporting_unavailable(owner.app_home)
        return None


def capture_active_failure(owner, record, *, storage=None):
    if storage is not None:
        # The caller owns recovery if this optional lookup invalidates its
        # shared snapshot. Never swallow a failed query in that transaction.
        _, _, failures = storage.operational_failure_services()
        failures.require_ready()
        return failures.get_active(problem_key(record))
    try:
        with owner.recovery_snapshot() as selected:
            return capture_active_failure(owner, record, storage=selected)
    except Exception:
        # Promotion may proceed, but cannot resolve an uncaptured episode.
        return None


def _recovery_action(record, *, unknown, rebuild=False):
    label = (
        "rebuild_index" if rebuild else "check_indexing_outcome" if unknown else "retry_indexing"
    )
    return RecoveryAction(
        action_id=label,
        capability_id=(
            "operational.recovery.inspect.v1"
            if unknown and not rebuild
            else "operational.recovery.indexing.v1"
        ),
        plugin_id=record.authorization.payload["provider_plugin_id"],
        binding_id=record.authorization_digest,
        target_id=record.job_id,
        label_key=label,
        mode="abandon" if rebuild else "reconcile" if unknown else "retry",
        expected_revision=record.acquisition_generation,
    )


def _observation(record, reason_code, *, preserve_unknown=False):
    unknown = (
        preserve_unknown
        or record.inflight_operation is not None
        and (record.terminal_provider_outcome != "not_committed")
    )
    payload = record.authorization.payload
    actions = ()
    if record.lifecycle_state in {
        Lifecycle.ACTIVE,
        Lifecycle.PROMOTION_RESERVED,
        Lifecycle.OUTCOME_UNKNOWN,
    }:
        actions = (_recovery_action(record, unknown=unknown),)
        if record.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN:
            actions += (_recovery_action(record, unknown=True, rebuild=True),)
    key = problem_key(record)
    return FailureObservation(
        problem_key=key,
        plugin_id=payload["provider_plugin_id"],
        operation=OPERATION,
        scope_id=key,
        diagnostic_code=(
            "indexing_outcome_unknown"
            if unknown
            else (
                "permission_unavailable"
                if reason_code.endswith("permission_registry_unavailable")
                else "resource_unavailable"
                if reason_code == "relevance.maintenance.native_layout_precondition_unavailable"
                else "indexing_failed"
            )
        ),
        evidence=evidence_for_record(record),
        actions=actions,
        outcome="outcome_unknown" if unknown else "failed",
    )


def current_promotion_proves_resolution(owner, record, failure):
    """Require current availability and independent proof of every earlier uncertainty."""
    if problem_key(record) != failure.problem_key or not owner.current_promotion_is_complete(
        record
    ):
        return False
    if failure.outcome != "outcome_unknown":
        return True
    with owner.recovery_snapshot() as storage:
        return _promotion_resolution_evidence(storage, record, failure) is not None


def _historical_attempt_is_settled(record):
    """Accept exact owner receipts, independently of current index availability."""
    if record.lifecycle_state is not Lifecycle.INVALIDATED:
        return False
    if record.inflight_operation is not None:
        return (
            record.terminal_provider_outcome == "not_committed"
            and record.terminal_provider_outcome_digest is not None
        )
    checkpoint = record.checkpoint
    # Finalization settles the original watermark after all earlier receipts.
    # Source growth can mark that checkpoint lagging while retaining its receipt.
    # An incomplete provider finalization stays partial even when the target grows.
    return (
        record.terminal_provider_outcome is None
        and record.terminal_provider_outcome_digest is None
        and checkpoint.coverage in (Coverage.COMPLETE, Coverage.LAGGING)
        and checkpoint.settled_operation_kind is OperationKind.FINALIZE
        and checkpoint.settled_operation_id is not None
        and checkpoint.provider_receipt_digest is not None
    )


def _promotion_resolution_evidence(storage, record, failure):
    """Read exact owner proof; a replacement's success alone never settles uncertainty."""
    _, _, failures = storage.operational_failure_services()
    if problem_key(record) != failure.problem_key:
        return None
    if failure.outcome != "outcome_unknown":
        return evidence_for_record(record)
    # Observations can replace the currently displayed Job. Retain every Job
    # whose uncertainty contributed to this episode, not just its latest row.
    jobs = set()
    after = 0
    while True:
        history = failures.history(failure.failure_id, limit=100, after=after)
        for event in history:
            if event.event_type != OBSERVED:
                continue
            observation = FailureObservation.from_payload(event.payload["observation"])
            if observation.outcome != "outcome_unknown":
                continue
            for item in observation.evidence:
                if item.target_type is not RelationTargetType.JOB:
                    return None
                jobs.add(item.target_id)
        if len(history) < 100:
            break
        after = history[-1].sequence
    if not jobs:
        return None
    proofs = []
    for job_id in sorted(jobs - {record.job_id}):
        prior = storage.projections.get(job_id)
        if (
            prior is None
            or problem_key(prior) != failure.problem_key
            or not _historical_attempt_is_settled(prior)
        ):
            return None
        proofs.append({"job_id": job_id, "proof": evidence_for_record(prior)[0].revision})
    if not proofs:
        return evidence_for_record(record)
    # Evidence revisions are owner-authored digests. Bind all retained settlement
    # proofs without exceeding the envelope's eight evidence-link limit; their
    # original Job links and observations remain in this episode's history.
    return (
        FailureEvidence(
            RelationTargetType.JOB,
            record.job_id,
            _canonical_digest(
                {"promotion": evidence_for_record(record)[0].revision, "settlements": proofs}
            ),
        ),
    )


def indexing_resolution_is_current(action, evidence, *, storage):
    record = storage.projections.get(action.target_id)
    if action.action_id == "rebuild_index":
        event = None if record is None else storage.projections.read_abandonment(record)
        return (
            event is not None
            and record.authorization_digest == action.binding_id
            and evidence == _abandonment_evidence(event)
        )
    return (
        record is not None
        and record.authorization_digest == action.binding_id
        and evidence_for_record(record) == evidence
        and promotion_metadata_is_current(record, storage=storage)
    )


def _resolve_promotion(owner, record, captured):
    from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict

    with owner.recovery_transaction() as (storage, service, scope):
        if not promotion_metadata_is_current(record, storage=storage):
            return
        evidence = _promotion_resolution_evidence(storage, record, captured)
        if evidence is None:
            return
        with suppress(OperationalFailureConflict):
            service.resolve_failure(
                failure_id=captured.failure_id,
                expected_revision=captured.revision,
                evidence=evidence,
                scope=scope,
            )


def report_maintenance_attempt(owner, attempt, *, captured=None):
    from .commands import mark_reporting_unavailable

    resolving = attempt.state is AttemptState.PROMOTED
    if resolving:
        if captured is None:
            return
    elif attempt.reason_code not in _FAILURE_REASONS and not (
        attempt.state is AttemptState.RECOVERED and captured is not None
    ):
        # Successful progress has no new failure observation to publish.
        return
    record = None
    try:
        if attempt.job_id is None:
            if attempt.reason_code in _FAILURE_REASONS:
                mark_reporting_unavailable(owner.app_home)
            return
        record = owner.read_recovery_record(attempt.job_id)
        if record.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN:
            from branespace.app.services.relevance.maintenance.abandonment import retirement_proof

            if retirement_proof(owner, record) is not None:
                return
        if resolving:
            if current_promotion_proves_resolution(owner, record, captured):
                _resolve_promotion(owner, record, captured)
        elif attempt.reason_code in _FAILURE_REASONS:
            _record_observation(
                owner,
                _observation(
                    record,
                    attempt.reason_code,
                    preserve_unknown=(
                        attempt.state is AttemptState.OUTCOME_UNKNOWN
                        or captured is not None
                        and captured.outcome == "outcome_unknown"
                    ),
                ),
            )
        elif attempt.state is AttemptState.RECOVERED and captured is not None:
            # The prior exact receipt is now known, while complete availability may still lag.
            _record_observation(
                owner,
                _observation(
                    record,
                    "indexing_failed",
                    preserve_unknown=captured.outcome == "outcome_unknown",
                ),
            )
    except Exception as error:
        if resolving:
            from branespace.app.services.relevance.maintenance.diagnostics import (
                report_maintenance_failure,
            )

            # The captured failure is already durable. An unavailable recovery
            # proof or resolution publication leaves it active; it loses no new
            # observation and must not poison reporting completeness forever.
            report_maintenance_failure(record, error, stage="report_resolution")
        else:
            mark_reporting_unavailable(owner.app_home)


def preflight_indexing_action(owner, action):
    from dataclasses import replace

    record = owner.read_recovery_record(action.target_id)
    if record.lifecycle_state is Lifecycle.PROMOTED:
        # The exact old Job may have completed while a prior recovery receipt
        # was pending. This branch admits only reading its current proof.
        expected = _recovery_action(record, unknown=action.mode == "reconcile")
        if (
            action.expected_revision > record.acquisition_generation
            or replace(expected, expected_revision=action.expected_revision) != action
        ):
            raise ValueError("indexing recovery action changed")
        owner.require_current_recovery_target(record)
        return record
    record = owner.read_exact_recovery_target(
        RelevanceExactRecoveryTarget(action.target_id, action.binding_id, action.expected_revision)
    )
    expected = _observation(
        record, "indexing_failed", preserve_unknown=action.mode == "reconcile"
    ).actions
    if action not in expected:
        raise ValueError("indexing recovery action changed")
    if action.action_id == "rebuild_index":
        from branespace.app.services.relevance.maintenance.abandonment import prepare_retirement

        prepare_retirement(owner, record)
        return record
    owner.require_current_recovery_target(record)
    return record


def execute_indexing_action(owner, failure, action):
    """Use only one exact Job; every bounded transition rechecks its existing fences."""
    record = preflight_indexing_action(owner, action)
    if problem_key(record) != failure.problem_key:
        raise ValueError("indexing recovery belongs to another failure")
    if action.action_id == "rebuild_index":
        from branespace.app.services.relevance.maintenance.abandonment import abandon_frozen_index

        event = abandon_frozen_index(owner, record, failure=failure)
        from .native_cleanup import cleanup_after_abandonment

        cleanup_after_abandonment(owner, record, event)
        return "succeeded", True, _abandonment_evidence(event)
    if record.lifecycle_state is Lifecycle.PROMOTED:
        resolved = current_promotion_proves_resolution(owner, record, failure)
        return ("succeeded" if resolved else "inconclusive"), resolved, evidence_for_record(record)
    if record.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN:
        return "outcome_unknown", False, evidence_for_record(record)
    if action.mode == "reconcile" and record.inflight_operation is None:
        return "inconclusive", False, evidence_for_record(record)
    for _ in range(MAX_RECOVERY_TRANSITIONS):
        attempt = owner.run_exact(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            acquisition_generation=record.acquisition_generation,
        )
        record = owner.read_recovery_record(record.job_id)
        if attempt.state is AttemptState.PROMOTED:
            resolved = current_promotion_proves_resolution(owner, record, failure)
            return (
                ("succeeded" if resolved else "inconclusive"),
                resolved,
                evidence_for_record(record),
            )
        if (
            record.inflight_operation is not None
            and record.terminal_provider_outcome != "not_committed"
        ):
            return "outcome_unknown", False, evidence_for_record(record)
        if attempt.state in {AttemptState.RETRY, AttemptState.INVALIDATED}:
            return "failed", False, evidence_for_record(record)
        if action.mode == "reconcile" or not attempt.more_work:
            return "inconclusive", False, evidence_for_record(record)
    return "inconclusive", False, evidence_for_record(record)


def inspect_indexing_recovery(owner, failure, action):
    """Read an old exact owner's proof without acquiring or replaying its work."""
    record = owner.read_recovery_record(action.target_id)
    payload = record.authorization.payload
    if (
        record.authorization_digest != action.binding_id
        or record.acquisition_generation < action.expected_revision
        or payload["provider_plugin_id"] != action.plugin_id
        or problem_key(record) != failure.problem_key
    ):
        raise ValueError("indexing recovery evidence changed")
    if action.action_id == "rebuild_index":
        from branespace.app.services.relevance.maintenance.abandonment import abandon_frozen_index

        event = abandon_frozen_index(owner, record, failure=failure, lookup_only=True)
        return True, _abandonment_evidence(event)
    return current_promotion_proves_resolution(owner, record, failure), evidence_for_record(record)


def _abandonment_evidence(event):
    return (FailureEvidence(RelationTargetType.EVENT, event.id, _canonical_digest(event.payload)),)


def reconcile_existing_indexing_failures(owner):
    """Startup-only observation and proof reconciliation, without executing work."""
    from .commands import mark_reporting_unavailable

    try:
        after = ""
        while True:
            records = owner.list_unresolved_recovery_records(after_job_id=after)
            for record in records:
                if (
                    _record_observation(
                        owner,
                        _observation(
                            record, "relevance.maintenance.embedding_effect_outcome_unknown"
                        ),
                    )
                    is None
                ):
                    return False
            if len(records) < 100:
                _reconcile_settled_indexing_failures(owner)
                from .native_cleanup import reconcile_native_cleanup

                return reconcile_native_cleanup(owner)
            after = records[-1].job_id
    except Exception:
        mark_reporting_unavailable(owner.app_home)
        return False


def _reconcile_settled_indexing_failures(owner):
    from branespace.app.services.relevance.maintenance.contracts import (
        RelevanceHostProjectionMaintenanceUnavailable,
    )

    after = ""
    while True:
        with owner.recovery_snapshot() as storage:
            _, _, store = storage.operational_failure_services()
            failures = store.list_active(limit=100, after=after)
        for failure in failures:
            if failure.operation != OPERATION:
                continue
            for item in failure.evidence:
                if item.target_type is not RelationTargetType.JOB:
                    continue
                with owner.recovery_snapshot() as storage:
                    prior = storage.projections.get(item.target_id)
                    if prior is None:
                        continue
                    # Known failures need current availability proof, including
                    # a promotion whose resolution observation was missed.
                    # Unknown effects retain their independent receipt/history
                    # proof requirements even when a successor is available.
                    # The incident scope spans compatible provider releases.
                    # Discover the current source/provider promotion; the proof
                    # below still checks the exact privacy, facets and authority
                    # scope, plus settlement of every historical unknown effect.
                    payload = prior.authorization.payload
                    promoted = storage.projections.get_promoted_for_source(
                        source_authority_id=payload["source_authority_id"],
                        source_corpus_id=payload["source_corpus_id"],
                        source_plugin_id=payload["source_plugin_id"],
                        provider_id=payload["provider_id"],
                        provider_plugin_id=payload["provider_plugin_id"],
                    )
                if promoted is None:
                    continue
                try:
                    proved = current_promotion_proves_resolution(owner, promoted, failure)
                except RelevanceHostProjectionMaintenanceUnavailable:
                    # Changed authority or configuration cannot prove current
                    # availability, and must not release the retained incident.
                    continue
                if proved:
                    _resolve_promotion(owner, promoted, failure)
                    break
        if len(failures) < 100:
            return
        after = failures[-1].failure_id
