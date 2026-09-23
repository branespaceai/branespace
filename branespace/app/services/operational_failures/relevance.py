"""Content-free maintenance observations and exact existing-owner recovery."""

import hashlib
from contextlib import suppress

from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as AttemptState,
)
from branespace.app.services.relevance.maintenance.runtime import (
    RelevanceExactRecoveryTarget,
    promotion_metadata_is_current,
    read_recovery_record,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.operational_failures import (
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


def capture_active_failure(owner, record):
    from .commands import read_active_failure

    try:
        return read_active_failure(owner.app_home, problem_key(record))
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
                else "indexing_failed"
            )
        ),
        evidence=evidence_for_record(record),
        actions=actions,
        outcome="outcome_unknown" if unknown else "failed",
    )


def current_promotion_proves_resolution(owner, record, failure):
    """A current complete promotion cannot settle some older unknown operation."""
    if problem_key(record) != failure.problem_key or (
        failure.outcome == "outcome_unknown"
        and not any(
            item.target_type is RelationTargetType.JOB and item.target_id == record.job_id
            for item in failure.evidence
        )
    ):
        return False
    return owner.current_promotion_is_complete(record)


def indexing_resolution_is_current(connection, action, evidence):
    record = read_recovery_record(connection, action.target_id)
    if action.action_id == "rebuild_index":
        from branespace.data_layer.sqlite.relevance.projections.abandonments import read_abandonment

        event = None if record is None else read_abandonment(connection, record)
        return (
            event is not None
            and record.authorization_digest == action.binding_id
            and evidence == _abandonment_evidence(event)
        )
    return (
        record is not None
        and record.authorization_digest == action.binding_id
        and evidence_for_record(record) == evidence
        and promotion_metadata_is_current(connection, record)
    )


def _resolve_promotion(owner, record, captured):
    from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict

    from .commands import operational_connection, service_for_connection

    with operational_connection(owner.app_home) as connection:
        service, transactions, _ = service_for_connection(connection)
        with transactions.transaction() as scope:
            if not promotion_metadata_is_current(connection, record):
                return
            with suppress(OperationalFailureConflict):
                service.resolve_failure(
                    failure_id=captured.failure_id,
                    expected_revision=captured.revision,
                    evidence=evidence_for_record(record),
                    scope=scope,
                )


def report_maintenance_attempt(owner, attempt, *, captured=None):
    from .commands import mark_reporting_unavailable, record_observation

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
        if attempt.state is AttemptState.PROMOTED:
            if captured is not None and current_promotion_proves_resolution(
                owner, record, captured
            ):
                _resolve_promotion(owner, record, captured)
        elif attempt.reason_code in _FAILURE_REASONS:
            record_observation(owner.app_home, _observation(record, attempt.reason_code))
        elif attempt.state is AttemptState.RECOVERED and captured is not None:
            # The prior exact receipt is now known, while complete availability may still lag.
            record_observation(
                owner.app_home,
                _observation(
                    record,
                    "indexing_failed",
                    preserve_unknown=captured.outcome == "outcome_unknown",
                ),
            )
    except Exception:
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
    """Startup-only admission of exact retained uncertain operation metadata."""
    from .commands import mark_reporting_unavailable, record_observation

    try:
        after = ""
        while True:
            records = owner.list_unresolved_recovery_records(after_job_id=after)
            for record in records:
                if (
                    record_observation(
                        owner.app_home,
                        _observation(
                            record, "relevance.maintenance.embedding_effect_outcome_unknown"
                        ),
                    )
                    is None
                ):
                    return False
            if len(records) < 100:
                return True
            after = records[-1].job_id
    except Exception:
        mark_reporting_unavailable(owner.app_home)
        return False
