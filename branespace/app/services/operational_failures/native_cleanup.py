"""Contract-owned cleanup recovery; status projection never invokes native DDL."""

from contextlib import suppress

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
    RecoveryAction,
)
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutUnavailable,
    NativeVectorRetirementInspection,
    NativeVectorRetirementReceipt,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord

OWNER = "kernel.storage.native_vector_layout"
OPERATION = "storage.native_vector_cleanup.v1"
CAPABILITY = "operational.recovery.index_cleanup.v1"
ACTIONS = frozenset({"clean_unused_index", "check_index_cleanup"})


def _key(job_id):
    return "native-index-cleanup:" + job_id


def _evidence(event):
    return (
        FailureEvidence(
            "event", event.id, "sha256:" + storage_payload_digest(to_json_compatible(event.payload))
        ),
    )


def _action(record, event, *, inspect_only=False):
    name = "check_index_cleanup" if inspect_only else "clean_unused_index"
    return RecoveryAction(
        name,
        "operational.recovery.inspect.v1" if inspect_only else CAPABILITY,
        OWNER,
        event.payload["request_digest"],
        record.job_id,
        name,
        "reconcile" if inspect_only else "abandon",
        record.acquisition_generation,
    )


def _target(action, storage):
    if action.action_id not in ACTIONS or action.plugin_id != OWNER:
        raise NativeVectorLayoutUnavailable("Native cleanup owner is unavailable.")
    record = storage.projections.get(action.target_id)
    event = None if record is None else storage.projections.read_abandonment(record)
    job = storage.runtime.get_job(action.target_id)
    if (
        event is None
        or job is None
        or job.state is not JobState.FAILED
        or event.payload["request_digest"] != action.binding_id
        or record.acquisition_generation != action.expected_revision
    ):
        raise NativeVectorLayoutUnavailable("Native cleanup target changed.")
    return ProjectionRetirementRecord(record.job_id, action.binding_id), event


def preflight_native_cleanup(owner, action):
    if owner._native_vector_layouts is None:
        raise NativeVectorLayoutUnavailable("Native cleanup operator is unavailable.")
    with owner.recovery_snapshot() as storage:
        return _target(action, storage)[0]


def native_cleanup_action_is_current(action, *, storage):
    try:
        _target(action, storage)
        return True
    except Exception:
        return False


def native_cleanup_resolution_is_current(action, evidence, *, storage):
    try:
        request, abandonment = _target(action, storage)
        if evidence == _evidence(abandonment):
            # The closed adapter confirmed there was never a native layout.
            # The failed, canonically abandoned Job cannot prepare one later.
            return True
        if len(evidence) != 1 or evidence[0].target_type.value != "event":
            return False
        event = storage.source.events.get_event(evidence[0].target_id)
        return (
            event is not None
            and _evidence(event) == evidence
            and event.source == OWNER
            and event.actor_id == "local.node.operator"
            and event.event_type == OWNER + ".settled.v1"
            and event.payload.get("step") == "retire"
            and event.payload.get("job_id") == request.job_id
            and event.payload.get("retirement_request_digest") == request.request_digest
            and event.payload.get("abandonment_event_id") == abandonment.id
            and event.payload.get("history") == storage.source.history.to_payload()
        )
    except Exception:
        return False


def _completion(owner, action, receipt):
    with owner.recovery_snapshot() as storage:
        request, abandonment = _target(action, storage)
        if receipt is None:
            evidence = _evidence(abandonment)
        else:
            if (
                type(receipt) is not NativeVectorRetirementReceipt
                or receipt.job_id != request.job_id
                or receipt.request_digest != request.request_digest
            ):
                raise NativeVectorLayoutUnavailable("Native cleanup receipt is invalid.")
            event = storage.source.events.get_event(receipt.completion_event_id)
            if event is None:
                raise NativeVectorLayoutUnavailable("Native cleanup completion is unavailable.")
            evidence = _evidence(event)
        if not native_cleanup_resolution_is_current(action, evidence, storage=storage):
            raise NativeVectorLayoutUnavailable("Native cleanup completion changed.")
        return evidence


def _inspect(owner, action):
    request = preflight_native_cleanup(owner, action)
    state = owner._native_vector_layouts.inspect_message_retirement(request)
    if state is not None and (
        type(state) is not NativeVectorRetirementInspection
        or state.job_id != request.job_id
        or state.request_digest != request.request_digest
    ):
        raise NativeVectorLayoutUnavailable("Native cleanup inspection is invalid.")
    return request, state


def _failure_matches(failure, action):
    if (
        failure.operation != OPERATION
        or failure.plugin_id != OWNER
        or failure.problem_key != _key(action.target_id)
        or failure.scope_id != action.target_id
    ):
        raise NativeVectorLayoutUnavailable("Native cleanup failure changed.")


def inspect_native_cleanup(owner, failure, action):
    _failure_matches(failure, action)
    request, state = _inspect(owner, action)
    if state is None:
        return True, _completion(owner, action, None)
    if state.object_present:
        return False, failure.evidence
    # Only retained intent plus exact absence can settle a lost acknowledgement.
    # This call is explicitly unable to enter DDL, including on a repeated request.
    receipt = owner._native_vector_layouts.retire_message_layout(request, reconcile_only=True)
    return True, _completion(owner, action, receipt)


def execute_native_cleanup(owner, failure, action):
    _failure_matches(failure, action)
    if action.action_id == "check_index_cleanup":
        resolved, evidence = inspect_native_cleanup(owner, failure, action)
        return "succeeded" if resolved else "inconclusive", resolved, evidence
    request = preflight_native_cleanup(owner, action)
    receipt = owner._native_vector_layouts.retire_message_layout(request)
    return "succeeded", True, _completion(owner, action, receipt)


def _observe(owner, record, event, state):
    # Failed inspection never offers effect authority. A retained DDL intent is
    # uncertain even when a new recovery request is made; it permits only a check.
    unknown = state is None or state.intent_event_id is not None
    action = _action(record, event, inspect_only=unknown)
    with owner.recovery_transaction() as (storage, service, scope):
        _target(action, storage)
        return service.observe_failure(
            FailureObservation(
                _key(record.job_id),
                OWNER,
                OPERATION,
                record.job_id,
                "index_cleanup_unconfirmed" if unknown else "index_cleanup_required",
                _evidence(event),
                (action,),
                "outcome_unknown" if unknown else "failed",
            ),
            scope=scope,
        )


def _resolve(owner, captured, action, evidence):
    if captured is None:
        return
    with owner.recovery_transaction() as (storage, service, scope):
        if native_cleanup_resolution_is_current(action, evidence, storage=storage):
            with suppress(OperationalFailureConflict):
                service.resolve_failure(
                    failure_id=captured.failure_id,
                    expected_revision=captured.revision,
                    evidence=evidence,
                    scope=scope,
                )


def _active(owner, job_id):
    with owner.recovery_snapshot() as storage:
        _, _, store = storage.operational_failure_services()
        return store.get_active(_key(job_id))


def _report_unavailable(owner):
    from .commands import mark_reporting_unavailable

    mark_reporting_unavailable(owner.app_home, storage_provider=owner._storage.provider)


def cleanup_after_abandonment(owner, record, event):
    """Finish the explicitly requested rebuild; cleanup cannot undo logical retirement."""
    if owner._native_vector_layouts is None:
        return
    action = _action(record, event)
    try:
        captured = _active(owner, record.job_id)
        request = preflight_native_cleanup(owner, action)
        receipt = owner._native_vector_layouts.retire_message_layout(request)
        _resolve(owner, captured, action, _completion(owner, action, receipt))
    except Exception:
        try:
            try:
                _, state = _inspect(owner, action)
            except Exception:
                state = None
            _observe(owner, record, event, state)
        except Exception:
            _report_unavailable(owner)


def _reconcile_one(owner, request):
    with owner.recovery_snapshot() as storage:
        record = storage.projections.get(request.job_id)
        event = None if record is None else storage.projections.read_abandonment(record)
    if event is None or event.payload["request_digest"] != request.request_digest:
        raise NativeVectorLayoutUnavailable("Native cleanup inventory changed.")
    action = _action(record, event, inspect_only=True)
    captured = _active(owner, request.job_id)
    try:
        _, state = _inspect(owner, action)
    except Exception:
        _observe(owner, record, event, None)
        return
    if state is not None and state.object_present:
        _observe(owner, record, event, state)
        return
    receipt = (
        None
        if state is None
        else owner._native_vector_layouts.retire_message_layout(request, reconcile_only=True)
    )
    _resolve(owner, captured, action, _completion(owner, action, receipt))


def reconcile_native_cleanup(owner):
    """Startup-only inventory/receipt reconciliation. Never starts or repeats DDL."""
    port = owner._native_vector_layouts
    if port is None:
        return True
    try:
        seen, after = set(), ""
        while True:
            pending = port.list_pending_message_retirements(after_job_id=after, limit=100)
            for request in pending:
                _reconcile_one(owner, request)
                seen.add(request.job_id)
            if len(pending) < 100:
                break
            after = pending[-1].job_id
        # Completion can predate publication of the operational resolution.
        after = ""
        while True:
            with owner.recovery_snapshot() as storage:
                _, _, store = storage.operational_failure_services()
                failures = store.list_active(limit=100, after=after)
            for failure in failures:
                if failure.operation == OPERATION and failure.scope_id not in seen:
                    with owner.recovery_snapshot() as storage:
                        record = storage.projections.get(failure.scope_id)
                        event = (
                            None if record is None else storage.projections.read_abandonment(record)
                        )
                    if event is None:
                        raise NativeVectorLayoutUnavailable(
                            "Native cleanup history is unavailable."
                        )
                    _reconcile_one(
                        owner,
                        ProjectionRetirementRecord(record.job_id, event.payload["request_digest"]),
                    )
            if len(failures) < 100:
                return True
            after = failures[-1].failure_id
    except Exception:
        _report_unavailable(owner)
        return False
